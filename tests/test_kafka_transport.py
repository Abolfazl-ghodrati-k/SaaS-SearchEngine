"""Durability boundaries: schema, publish callbacks and manual offset handling."""

from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from search_platform.configuration.settings import Settings
from search_platform.events.broker import publish
from search_platform.events.schema import CatalogEvent
from search_platform.events.worker import handle_message


def event(**changes):
    value = dict(
        schema_version=1,
        event_id=uuid4(),
        tenant_id="tenant",
        source_id="source",
        event_type="projection",
        entity_type="item",
        entity_id="product",
        canonical_revision=1,
        incarnation=uuid4(),
        mutation_at=datetime.now(UTC),
        correlation_id="mutation",
        intent={"work_id": str(uuid4()), "placement_bucket": 0},
    )
    value.update(changes)
    return CatalogEvent.model_validate(value)


def settings():
    return Settings(database_url="postgresql+psycopg://unused", auth_signing_key="x" * 32)


@pytest.mark.parametrize(
    "changes",
    [
        {"canonical_revision": 0},
        {"canonical_revision": True},
        {"schema_version": 2},
        {"schema_version": True},
        {"intent": {}},
        {"mutation_at": datetime(2026, 10, 16)},
        {"tenant_id": ""},
        {"intent": {"work_id": "bad", "placement_bucket": 0}},
        {"intent": {"work_id": str(uuid4()), "placement_bucket": -1}},
    ],
)
def test_invalid_envelope(changes):
    with pytest.raises((ValidationError, ValueError)):
        event(**changes)


def test_event_roundtrip_stable_partition_and_additive_evolution():
    item = event()
    assert CatalogEvent.model_validate_json(item.model_dump_json()) == item
    assert CatalogEvent.model_validate({**item.model_dump(), "additive_v1": "ignored"}) == item
    assert item.partition_key() != event(tenant_id="foreign").partition_key()
    assert item.partition_key() == item.model_copy(update={"canonical_revision": 2}).partition_key()


@pytest.mark.parametrize("failure", ["delivery", "remaining", "no_callback", "queue_full"])
def test_publish_requires_delivery_confirmation(failure):
    client = Mock()
    if failure == "queue_full":
        client.produce.side_effect = BufferError
    elif failure != "no_callback":
        client.produce.side_effect = lambda *a, **k: k["on_delivery"](
            RuntimeError() if failure == "delivery" else None,
            Mock(partition=lambda: 2, offset=lambda: 9),
        )
    client.flush.return_value = 1 if failure == "remaining" else 0
    with pytest.raises((RuntimeError, BufferError)):
        publish(client, "changes", b"key", b"value")


def test_publish_returns_acknowledged_broker_location():
    client = Mock()
    client.produce.side_effect = lambda *a, **k: k["on_delivery"](
        None, Mock(partition=lambda: 2, offset=lambda: 9)
    )
    client.flush.return_value = 0
    assert publish(client, "changes", b"key", b"value") == (2, 9)


@pytest.mark.parametrize("complete", [False, True])
def test_offset_after_durable_handling_only(monkeypatch, complete):
    import search_platform.events.worker as worker

    item = event()
    client = Mock()
    message = Mock(
        value=lambda: item.model_dump_json().encode(),
        key=item.partition_key,
        topic=lambda: "changes",
        partition=lambda: 1,
        offset=lambda: 42,
    )
    order = []
    monkeypatch.setattr(worker, "process_event", lambda *a: order.append("durable") or complete)
    monkeypatch.setattr(worker, "authoritative_event", lambda *a: {"processing_attempts": 0})
    monkeypatch.setattr(worker, "intent_state", lambda *a: "retry_wait")
    client.commit.side_effect = lambda **k: order.append("commit")
    assert handle_message(client, Mock(), Mock(), Mock(), settings(), message, "worker") is complete
    if complete:
        assert order == ["durable", "commit"]
        client.commit.assert_called_once_with(message=message, asynchronous=False)
        client.seek.assert_not_called()
    else:
        client.commit.assert_not_called()
        client.seek.assert_called_once()
        assert order == ["durable"]


def test_processing_exception_never_commits(monkeypatch):
    import search_platform.events.worker as worker

    item = event()
    client = Mock()
    message = Mock(value=lambda: item.model_dump_json().encode(), key=item.partition_key)
    monkeypatch.setattr(
        worker, "process_event", Mock(side_effect=RuntimeError("engine unavailable"))
    )
    with pytest.raises(RuntimeError):
        handle_message(client, Mock(), Mock(), Mock(), settings(), message, "worker")
    client.commit.assert_not_called()


def test_corrupt_partition_key_cannot_invoke_handler(monkeypatch):
    import search_platform.events.worker as worker

    item = event()
    client, handler = Mock(), Mock()
    message = Mock(
        value=lambda: item.model_dump_json().encode(),
        key=lambda: b"foreign",
        partition=lambda: 1,
        offset=lambda: 42,
    )
    monkeypatch.setattr(worker, "process_event", handler)
    monkeypatch.setattr(worker, "publish", Mock())
    assert handle_message(client, Mock(), Mock(), Mock(), settings(), message, "worker")
    handler.assert_not_called()
    client.commit.assert_called_once_with(message=message, asynchronous=False)


def test_retry_exhaustion_acknowledges_dlq_before_source_offset(monkeypatch):
    import search_platform.events.worker as worker

    item = event()
    order = []
    client, deadletters = Mock(), Mock()
    message = Mock(
        value=lambda: item.model_dump_json().encode(),
        key=item.partition_key,
        topic=lambda: "changes",
        partition=lambda: 1,
        offset=lambda: 42,
    )
    monkeypatch.setattr(worker, "process_event", lambda *a: False)
    monkeypatch.setattr(worker, "authoritative_event", lambda *a: {"processing_attempts": 10})
    monkeypatch.setattr(worker, "intent_state", lambda *a: "retry_wait")
    monkeypatch.setattr(worker, "publish", lambda *a: order.append("dlq_ack") or (0, 1))
    monkeypatch.setattr(worker, "handled", lambda *a: order.append("durable_quarantine"))
    client.commit.side_effect = lambda **k: order.append("offset")
    assert handle_message(client, deadletters, Mock(), Mock(), settings(), message, "worker")
    assert order == ["dlq_ack", "durable_quarantine", "offset"]
