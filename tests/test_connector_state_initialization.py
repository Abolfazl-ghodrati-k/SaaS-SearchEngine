"""Real SQLite sidecars with deterministic local lock and initialization faults."""

import hashlib
import hmac
import json
import sqlite3
from contextlib import closing

import httpx
import pytest

from search_platform.connectors import catalog_connectors as connectors


def fault_connections(monkeypatch, code=None, persistent=False, on_fault=None):
    original = sqlite3.connect
    opened = []

    class Connection(sqlite3.Connection):
        attempts = 0
        closed = False

        def execute(self, statement, *args, **kwargs):
            if statement == "PRAGMA journal_mode=WAL":
                self.attempts += 1
                if code is not None and (persistent or self.attempts == 1):
                    if on_fault:
                        on_fault()
                    error = sqlite3.OperationalError(
                        "database is locked" if code == sqlite3.SQLITE_BUSY else "disk I/O error"
                    )
                    error.sqlite_errorcode = code
                    raise error
            return super().execute(statement, *args, **kwargs)

        def close(self):
            self.closed = True
            super().close()

    def connect(*args, **kwargs):
        connection = original(*args, factory=Connection, **kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr(connectors.sqlite3, "connect", connect)
    return opened, original


def platform_client(posts, *, binding_failure=False):
    def respond(request):
        if request.method == "POST":
            posts.append(json.loads(request.content))
            return httpx.Response(202, json={"status": "accepted"})
        if request.url.path == "/v1/canonical/owned-item-scope":
            return httpx.Response(
                503 if binding_failure else 200,
                json={
                    "tenant_id": "tenant",
                    "source_id": "source",
                    "authority_generation": 1,
                    "scope_epoch": 1,
                },
            )
        return httpx.Response(404, json={})

    return httpx.Client(base_url="https://platform.invalid", transport=httpx.MockTransport(respond))


@pytest.mark.parametrize("transport", ["export", "webhook"])
def test_transient_wal_lock_preserves_durable_delivery_and_checkpoint(
    monkeypatch, tmp_path, transport
):
    opened, original = fault_connections(monkeypatch, sqlite3.SQLITE_BUSY)
    posts = []
    record = {"entity_type": "brand", "entity_id": "brand", "payload": {"name": "durable"}}
    with platform_client(posts) as client:
        platform = connectors.PlatformClient(client, "source", "test-token")
        if transport == "export":
            path = tmp_path / "export.ndjson"
            path.write_text(json.dumps(record) + "\n")
            assert connectors.ExportConnector(platform).import_ndjson(path, "run") == 1
            assert connectors.ExportConnector(platform).import_ndjson(path, "run") == 1
            state = path.with_name(path.name + ".search-platform.sqlite")
            with closing(original(state)) as restored:
                assert restored.execute("PRAGMA journal_mode").fetchone() == ("wal",)
                assert restored.execute("SELECT done FROM export_job").fetchall() == [(1,)]
        else:
            with httpx.Client(
                base_url="https://remote.invalid",
                transport=httpx.MockTransport(lambda _: httpx.Response(200, json=record)),
            ) as remote:
                connector = connectors.RestWebhookConnector(
                    platform, remote, tmp_path / "webhook.sqlite", b"k" * 32
                )
                try:
                    assert connector.db.execute("PRAGMA synchronous").fetchone() == (2,)
                    assert connector.db.execute("PRAGMA busy_timeout").fetchone() == (10000,)
                    body = json.dumps({"entity_type": "brand", "entity_id": "brand"}).encode()
                    signature = hmac.new(b"k" * 32, body, hashlib.sha256).hexdigest()
                    assert not connector.webhook("delivery", body, signature)
                    assert connector.webhook("delivery", body, signature)
                    assert connector.refresh_one()
                    assert not connector.refresh_one()
                finally:
                    connector.close()
    assert len(posts) == 1
    assert all(connection.attempts == 2 and connection.closed for connection in opened)


def test_persistent_wal_busy_keeps_the_existing_ten_second_budget_and_closes_state(
    monkeypatch, tmp_path
):
    opened, _ = fault_connections(monkeypatch, sqlite3.SQLITE_BUSY, persistent=True)
    clock = [0.0]
    monkeypatch.setattr(connectors.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        connectors.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    posts = []
    with platform_client(posts) as client, httpx.Client() as remote:
        with pytest.raises(connectors.ConnectorFailure, match="CONNECTOR_STATE_BUSY"):
            connectors.RestWebhookConnector(
                connectors.PlatformClient(client, "source", "test-token"),
                remote,
                tmp_path / "busy.sqlite",
                b"k" * 32,
            )
    assert 9.99 <= clock[0] <= 10
    assert opened[0].closed and posts == []


def test_non_busy_initialization_fault_closes_state_without_retry(monkeypatch, tmp_path):
    opened, _ = fault_connections(monkeypatch, sqlite3.SQLITE_IOERR)
    with platform_client([]) as client, httpx.Client() as remote:
        with pytest.raises(sqlite3.OperationalError, match="disk I/O"):
            connectors.RestWebhookConnector(
                connectors.PlatformClient(client, "source", "test-token"),
                remote,
                tmp_path / "io.sqlite",
                b"k" * 32,
            )
    assert opened[0].attempts == 1 and opened[0].closed


def test_busy_wait_that_consumes_deadline_is_not_retried(monkeypatch, tmp_path):
    clock = [0.0]
    opened, _ = fault_connections(
        monkeypatch,
        sqlite3.SQLITE_BUSY,
        on_fault=lambda: clock.__setitem__(0, 10.0),
    )
    monkeypatch.setattr(connectors.time, "monotonic", lambda: clock[0])
    with platform_client([]) as client, httpx.Client() as remote:
        with pytest.raises(connectors.ConnectorFailure, match="CONNECTOR_STATE_BUSY"):
            connectors.RestWebhookConnector(
                connectors.PlatformClient(client, "source", "test-token"),
                remote,
                tmp_path / "elapsed.sqlite",
                b"k" * 32,
            )
    assert opened[0].attempts == 1 and opened[0].closed


def test_routing_lookup_failure_closes_initialized_sidecar(monkeypatch, tmp_path):
    opened, _ = fault_connections(monkeypatch)
    with platform_client([], binding_failure=True) as client, httpx.Client() as remote:
        with pytest.raises(connectors.ConnectorFailure, match="PLATFORM_503"):
            connectors.RestWebhookConnector(
                connectors.PlatformClient(client, "source", "test-token"),
                remote,
                tmp_path / "binding.sqlite",
                b"k" * 32,
            )
    assert opened[0].closed
