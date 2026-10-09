"""Protected, bounded, credential/payload-free operational HTTP telemetry."""

from fastapi.testclient import TestClient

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
    records = [
        record.message for record in caplog.records if record.name == "search_platform.requests"
    ]
    assert any("route=/v1/search" in value and "status=401" in value for value in records)
    assert all(
        "private-query" not in value and "private-credential" not in value for value in records
    )


def test_invalid_non_ascii_monitoring_bearer_is_hidden(monkeypatch):
    monkeypatch.setenv("TELEMETRY_TOKEN", "m" * 32)
    with TestClient(app) as client:
        assert client.get("/metrics", headers={b"Authorization": b"Bearer \xff"}).status_code == 404
