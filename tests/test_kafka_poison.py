"""Poison transport copies cannot block partitions or replace SQL authority."""

import json
import os
from unittest.mock import Mock

import pytest
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_kafka_integration import events
from test_kafka_transport import event, settings
from test_projection import projection as projection

from search_platform.events import worker
from search_platform.events.schema import CatalogEvent
from search_platform.events.store import (
    EventAuthorityMismatch,
    claim_delivery,
    delivery_result,
    recover_stalled_delivery,
)


@pytest.mark.parametrize("kind", ["size", "missing", "json", "schema", "key", "authority"])
@pytest.mark.parametrize("dlq_fails", [False, True])
def test_poison_quarantine_is_bounded_redacted_and_acknowledged_before_commit(
    monkeypatch, kind, dlq_fails
):
    item, cfg = event(), settings()
    raw = item.model_dump_json().encode()
    if kind == "size":
        raw = b"private-secret" * 1000
    elif kind == "missing":
        raw = None
    elif kind == "json":
        raw = b"private-secret:invalid-json"
    elif kind == "schema":
        raw = json.dumps(
            {**item.model_dump(mode="json"), "schema_version": 2, "private": "private-secret"}
        ).encode()
    message = Mock(
        value=lambda: raw,
        key=lambda: b"private-secret" if kind == "key" else item.partition_key(),
        topic=lambda: cfg.kafka_catalog_topic,
        partition=lambda: 1,
        offset=lambda: 9,
    )
    client, deadletters = Mock(), Mock()
    handler = Mock(side_effect=EventAuthorityMismatch("private-secret"))
    monkeypatch.setattr(worker, "process_event", handler)
    order, evidence = [], []

    def publish(*args):
        evidence.append(args)
        order.append("dlq")
        if dlq_fails:
            raise RuntimeError("broker unavailable")

    monkeypatch.setattr(worker, "publish", publish)
    client.commit.side_effect = lambda **kw: order.append("commit")
    if dlq_fails:
        with pytest.raises(RuntimeError, match="broker unavailable"):
            worker.handle_message(client, deadletters, Mock(), Mock(), cfg, message, "worker")
        assert order == ["dlq"]
        client.commit.assert_not_called()
    else:
        assert worker.handle_message(client, deadletters, Mock(), Mock(), cfg, message, "worker")
        assert order == ["dlq", "commit"]
        client.commit.assert_called_once_with(message=message, asynchronous=False)
    assert "private-secret" not in str(evidence)
    if kind != "authority":
        handler.assert_not_called()
    record = json.loads(evidence[0][3])
    assert set(record) == {"schema_version", "reason", "topic", "partition", "offset"}
    assert record["offset"] == 9


@pytest.mark.parametrize(
    "failure", [RuntimeError("engine unavailable"), ValueError("non-envelope fault")]
)
def test_operational_errors_are_never_quarantined_or_acknowledged(monkeypatch, failure):
    item = event()
    message = Mock(value=lambda: item.model_dump_json().encode(), key=item.partition_key)
    client, publish = Mock(), Mock()
    monkeypatch.setattr(worker, "process_event", Mock(side_effect=failure))
    monkeypatch.setattr(worker, "publish", publish)
    with pytest.raises(type(failure)):
        worker.handle_message(client, Mock(), Mock(), Mock(), settings(), message, "worker")
    client.commit.assert_not_called()
    publish.assert_not_called()


@pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real dependencies required")
def test_stalled_delivery_recovers_same_authority_without_stealing_live_or_failed_work(projection):
    f, tenant = projection, projection["tenants"][0]
    assert post(f, body()).status_code == 202
    assert post(f, body(), token=f["tokens"][1]).status_code == 202
    row = claim_delivery(f["worker"], tenant)
    item = CatalogEvent.from_row(row)
    delivery_result(f["worker"], row, 0, 10)
    assert recover_stalled_delivery(f["worker"], tenant) == 0
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.kafka_event SET delivered_at=clock_timestamp()-interval '181 seconds',"
                "processing_attempts=2 WHERE tenant_id=:t"
            ),
            {"t": tenant},
        )
    assert recover_stalled_delivery(f["worker"], f["tenants"][1]) == 0
    assert recover_stalled_delivery(f["worker"], tenant) == 1
    recovered = events(f)[0]
    assert CatalogEvent.from_row(recovered) == item
    assert recovered["processing_attempts"] == 2
    assert recovered["last_error"] == "KAFKA_STALLED_TRANSPORT_REPLAY"
    retry = claim_delivery(f["worker"], tenant)
    assert retry["event_id"] == row["event_id"]
    delivery_result(f["worker"], retry, 0, 11)
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.kafka_event SET delivered_at=clock_timestamp()-interval '181 seconds',"
                "lease_token=:lease,lease_until=clock_timestamp()+interval '30 seconds' WHERE tenant_id=:t"
            ),
            {"t": tenant, "lease": row["lease_token"]},
        )
    assert recover_stalled_delivery(f["worker"], tenant) == 0
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.kafka_event SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:t"
            ),
            {"t": tenant},
        )
    assert recover_stalled_delivery(f["worker"], tenant) == 1
    # A late acknowledgement from the expired producer cannot hide this reset.
    delivery_result(f["worker"], row, 0, 12)
    assert events(f)[0]["delivered_at"] is None
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.kafka_event SET delivered_at=clock_timestamp()-interval '181 seconds',"
                "partition_id=0,offset_id=13,failed_at=clock_timestamp() WHERE tenant_id=:t"
            ),
            {"t": tenant},
        )
    assert recover_stalled_delivery(f["worker"], tenant) == 0


@pytest.mark.parametrize("limit", [0, 101, True])
def test_recovery_batch_rejects_unbounded_requests(limit):
    with pytest.raises(ValueError):
        recover_stalled_delivery(Mock(), "tenant", limit)
