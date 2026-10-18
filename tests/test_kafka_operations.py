"""Operational probes fail closed; replay and evidence retention keep authority."""

from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from search_platform.configuration.settings import Settings
from search_platform.events import operations, store


def settings():
    return Settings(database_url="postgresql+psycopg://unused", auth_signing_key="x" * 32)


def probe(monkeypatch, offsets=(4, 7), watermarks=((2, 10), (0, 9))):
    client = Mock()
    client.list_topics.return_value = SimpleNamespace(
        topics={
            settings().kafka_catalog_topic: SimpleNamespace(
                error=None, partitions={0: None, 1: None}
            )
        }
    )
    client.committed.return_value = [
        SimpleNamespace(partition=p, offset=o, error=None) for p, o in enumerate(offsets)
    ]
    client.get_watermark_offsets.side_effect = watermarks
    constructor = Mock(return_value=client)
    monkeypatch.setattr(operations, "Consumer", constructor)
    return client, constructor


def test_actual_group_lag_is_not_sql_queue_depth_and_probe_never_joins_group(monkeypatch):
    client, constructor = probe(monkeypatch)
    result = operations.kafka_lag(settings())
    assert result["status"] == "known" and result["lag"] == 8
    assert result["partitions"][0]["low_offset"] == 2
    assert result["scope"] == "deployment_consumer_group_all_tenants"
    assert constructor.call_args.args[0]["enable.auto.commit"] is False
    client.subscribe.assert_not_called()
    client.commit.assert_not_called()
    client.close.assert_called_once()


@pytest.mark.parametrize("offset", [-1001, 1, 11])
def test_unknown_or_expired_offset_cannot_claim_healthy_or_qualify_retention(monkeypatch, offset):
    client, _ = probe(monkeypatch, offsets=(offset, 7))
    result = operations.kafka_lag(settings())
    assert result["status"] == "degraded"
    assert result["partitions"][0]["offset_state"] != "known"
    client.close.assert_called_once()


@pytest.mark.parametrize("failure", ["metadata", "watermark", "incomplete", "invalid_watermark"])
def test_broker_probe_failure_is_unknown_and_redacted(monkeypatch, failure):
    client, _ = probe(monkeypatch)
    if failure == "metadata":
        client.list_topics.side_effect = RuntimeError("credential-secret")
    elif failure == "watermark":
        client.get_watermark_offsets.side_effect = RuntimeError("credential-secret")
    elif failure == "incomplete":
        client.committed.return_value = []
    else:
        client.get_watermark_offsets.side_effect = ((5, 3), (0, 9))
    result = operations.kafka_lag(settings())
    assert result["status"] == "unknown" and result["lag"] is None
    assert "credential-secret" not in str(result)
    client.close.assert_called_once()


@pytest.mark.parametrize(
    "limit,before,bounds",
    [
        (0, datetime.now(UTC), []),
        (1001, datetime.now(UTC), []),
        (True, datetime.now(UTC), []),
        (1, datetime.now(), []),
        (1, datetime.now(UTC), [{"partition_id": 0, "low_offset": -1, "committed_offset": 10}]),
        (1, datetime.now(UTC), [{"partition_id": 0, "low_offset": 2}]),
        (1, datetime.now(UTC), [{"partition_id": 0, "low_offset": 2, "committed_offset": True}]),
        (1, datetime.now(UTC), [{"partition_id": 0, "low_offset": 2, "committed_offset": 3}] * 2),
    ],
)
def test_retention_rejects_unsafe_inputs_before_opening_database(limit, before, bounds):
    with pytest.raises(ValueError):
        store.prune_completed(Mock(), "tenant", before, limit, bounds)


def replay_connection(monkeypatch, **changes):
    item = {
        "origin": "projection",
        "intent": {"work_id": str(uuid4())},
        "entity_id": "item",
        "handled_at": None,
        "failed_at": datetime.now(UTC),
        "leased": False,
    }
    item.update(changes)
    work = {"state": "retry_wait", "lease_until": None, "leased": False}
    connection = Mock()
    replies = [item, work, item]
    connection.execute.side_effect = lambda *a, **k: Mock(
        mappings=lambda: Mock(one=lambda: replies.pop(0), one_or_none=lambda: replies.pop(0))
    )

    @contextmanager
    def transaction(*a):
        yield connection

    monkeypatch.setattr(store, "worker_transaction", transaction)
    return connection, work


@pytest.mark.parametrize(
    "changes",
    [
        {"handled_at": datetime.now(UTC)},
        {"failed_at": None},
        {"leased": True},
    ],
)
def test_replay_refuses_completed_unfailed_and_active_delivery(monkeypatch, changes):
    connection, _ = replay_connection(monkeypatch, **changes)
    with pytest.raises(ValueError):
        store.replay(Mock(), "tenant", uuid4())
    assert not any(str(c.args[0]).startswith("UPDATE") for c in connection.execute.call_args_list)


@pytest.mark.parametrize("state", ["completed", "superseded", "cancelled"])
def test_replay_cannot_turn_terminal_source_history_into_new_work(monkeypatch, state):
    connection, work = replay_connection(monkeypatch)
    work["state"] = state
    with pytest.raises(ValueError, match="terminal"):
        store.replay(Mock(), "tenant", uuid4())
    assert connection.execute.call_count == 3


def test_replay_uses_source_lock_order_and_never_claims_recovery_before_visibility(monkeypatch):
    connection, _ = replay_connection(monkeypatch)
    result = store.replay(Mock(), "tenant", uuid4())
    assert "platform.outbox" in str(connection.execute.call_args_list[1].args[0])
    assert "FOR UPDATE NOWAIT" in str(connection.execute.call_args_list[1].args[0])
    assert result["status"] == "replay_scheduled"
    assert result["recovery_qualified"] is False


def test_never_used_empty_partitions_have_zero_lag_without_inventing_commits(monkeypatch):
    client, _ = probe(monkeypatch, offsets=(-1001, -1001), watermarks=((0, 0), (0, 0)))
    result = operations.kafka_lag(settings())
    assert result["status"] == "known" and result["lag"] == 0
    assert all(
        p["offset_state"] == "empty" and p["committed_offset"] is None for p in result["partitions"]
    )
    client.commit.assert_not_called()
