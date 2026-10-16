"""Protected, bounded, credential/payload-free operational HTTP telemetry."""

from fastapi.testclient import TestClient
from test_acceptance import setup as setup

from search_platform.main import app


def test_metrics_are_disabled_by_default_and_private_when_enabled(monkeypatch):
    monkeypatch.delenv("TELEMETRY_TOKEN", raising=False)
    with TestClient(app) as client:
        assert client.get("/metrics").status_code == 404
    monkeypatch.setenv("TELEMETRY_TOKEN", "m" * 32)
    with TestClient(app) as client:
        assert (
            client.get("/metrics", headers={"Authorization": "Bearer invalid"}).status_code == 404
        )
        client.get("/health/live")
        response = client.get("/metrics", headers={"Authorization": "Bearer " + "m" * 32})
        assert response.status_code == 200
        value = response.json()
        assert (
            value["requests"] == 1
            and value["inflight"] == 0
            and value["status_counts"] == {"200": 1}
        )
        assert (
            len(value["latency_bucket_counts"]) == 13 and sum(value["latency_bucket_counts"]) == 1
        )
        assert "m" * 32 not in response.text


def test_request_trace_logs_route_template_without_query_or_credential(monkeypatch, caplog):
    import logging

    caplog.set_level(logging.INFO, logger="search_platform.requests")
    with TestClient(app) as client:
        response = client.get(
            "/v1/search?q=private-query", headers={"Authorization": "Bearer private-credential"}
        )
        assert response.status_code == 401
        assert response.headers["x-request-id"] == response.json()["request_id"]
    records = [
        record.message for record in caplog.records if record.name == "search_platform.requests"
    ]
    assert any("route=/v1/search" in value and "status=401" in value for value in records)
    assert all(
        "private-query" not in value and "private-credential" not in value for value in records
    )


def test_successful_response_correlation_is_generated_and_not_caller_controlled():
    from uuid import UUID

    with TestClient(app) as client:
        first = client.get("/health/live", headers={"X-Request-ID": "caller-controlled"})
        second = client.get("/health/live")
    assert first.status_code == second.status_code == 200
    assert UUID(first.headers["x-request-id"])
    assert first.headers["x-request-id"] != second.headers["x-request-id"]


def test_invalid_non_ascii_monitoring_bearer_is_hidden(monkeypatch):
    monkeypatch.setenv("TELEMETRY_TOKEN", "m" * 32)
    with TestClient(app) as client:
        assert client.get("/metrics", headers={b"Authorization": b"Bearer \xff"}).status_code == 404


def test_performance_diagnostics_are_opt_in_and_payload_free(monkeypatch, caplog):
    import json
    import logging

    caplog.set_level(logging.INFO, logger="search_platform.requests")
    monkeypatch.setenv("PERFORMANCE_DIAGNOSTICS", "false")
    with TestClient(app) as client:
        assert client.get("/v1/search").status_code == 401
    assert not any("search_phases" in record.message for record in caplog.records)
    caplog.clear()
    monkeypatch.setenv("PERFORMANCE_DIAGNOSTICS", "true")
    with TestClient(app) as client:
        assert (
            client.get(
                "/v1/search?q=secret-query", headers={"Authorization": "Bearer secret-token"}
            ).status_code
            == 401
        )
    messages = [record.message for record in caplog.records if "search_phases" in record.message]
    assert len(messages) == 1
    phases = json.loads(messages[0].split("search_phases ", 1)[1])
    assert phases["status"] == 401 and phases["http_ms"] >= 0
    assert "secret-query" not in messages[0] and "secret-token" not in messages[0]


def test_connection_lifetime_metrics_cover_engine_io_and_sql_rollback(setup, monkeypatch):
    import httpx
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import DataError

    from search_platform.infrastructure.opensearch import OpenSearch
    from search_platform.infrastructure.performance import measuring
    from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

    claims = verify_bearer("Bearer " + setup["tokens"][0], setup["settings"])
    adapter = OpenSearch(setup["settings"])
    monkeypatch.setattr(
        adapter.client, "request", lambda *args, **kwargs: httpx.Response(200, json={})
    )
    try:
        with measuring(True) as phases:
            with pytest.raises(DataError):
                with authenticated_transaction(setup["runtime"], claims) as (c, _):
                    adapter.request("GET", "/_cluster/health")
                    c.execute(text("SELECT 1/0"))
            assert phases["db_connections_active"] == 0
            assert phases["connection_hold_count"] == 1
            assert phases["connection_hold_ms"] >= phases["opensearch_with_connection_ms"] > 0
            assert (
                phases["pool_size"] == 5
                and phases["pool_overflow"] == phases["pool_overflow_limit"] == 0
            )
            assert phases["sql.failed_count"] == 1
    finally:
        adapter.close()


def test_pool_waiters_are_measured_without_increasing_capacity(setup):
    import time
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from sqlalchemy import text

    from search_platform.infrastructure.database import build_engine
    from search_platform.infrastructure.performance import measured_connect, measuring

    engine = build_engine(setup["settings"].model_copy(update={"database_pool_size": 1}))
    started = Event()
    observed = []

    def waiter():
        with measuring(True) as phases:
            observed.append(phases)
            started.set()
            with measured_connect(engine) as c:
                assert c.execute(text("SELECT 1")).scalar_one() == 1
        return phases

    try:
        with engine.connect() as held, ThreadPoolExecutor(1) as pool:
            future = pool.submit(waiter)
            assert started.wait(2)
            until = time.monotonic() + 2
            while not observed[0].get("pool_waiting_requests_peak") and time.monotonic() < until:
                time.sleep(0.01)
            assert observed[0]["pool_waiting_requests_peak"] == 1
            assert observed[0]["pool_checkout_pending_peak"] == 1
            held.close()
            result = future.result(timeout=2)
        assert result["pool_waiting_checkout_count"] == 1
        assert result["db_connections_active"] == 0
        assert result["pool_size"] == 1 and result["pool_overflow"] == 0
    finally:
        engine.dispose()
