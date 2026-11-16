"""Current HTTP billing and v2 instrumentation, without external dependencies."""

import json
import logging
import os

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from search_platform.accounts import search_billing
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.http_boundary import HttpBoundary
from search_platform.infrastructure.local_provision import issue_token
from search_platform.infrastructure.slow_requests import SlowRequests
from search_platform.infrastructure.telemetry import HttpMetrics, RequestTelemetry
from search_platform.search import api, contextual


def test_key_creation_is_body_bounded_and_uncacheable_before_authentication(monkeypatch):
    from search_platform.accounts.api_keys import router

    app, calls, _ = make_app(monkeypatch, diagnostics=False)
    app.include_router(router)
    with TestClient(app) as client:
        response = client.post(
            "/v1/api-keys", content=b"x" * 16385, headers={"Content-Type": "application/json"}
        )
    assert response.status_code == 413
    assert response.headers["cache-control"] == "no-store"
    assert not calls["prepare"]


def make_app(monkeypatch, *, diagnostics=True, state="unbilled"):
    app = FastAPI()
    app.state.settings = Settings(
        database_url="postgresql+psycopg://unused:unused@127.0.0.1/unused",
        auth_signing_key="diagnostic-unit-signing-key-with-32-characters",
        performance_diagnostics=diagnostics,
    )
    app.state.http_metrics = HttpMetrics()
    app.state.slow_requests = SlowRequests()
    app.state.engine = object()
    app.state.search_engine = object()
    app.add_middleware(HttpBoundary)
    app.add_middleware(RequestTelemetry)
    app.include_router(api.router)
    calls = {"engine": [], "prepare": [], "settle": []}

    @app.exception_handler(AcceptanceError)
    async def rejected(request, error):
        return JSONResponse({"error": error.error.model_dump()}, status_code=error.status)

    def prepare(request, claims, route, payload, key):
        calls["prepare"].append(route)
        if state == "denied":
            raise AcceptanceError(402, "INSUFFICIENT_FUNDS", "Charge the wallet first.")
        if state == "unbilled":
            return None
        return {
            "state": "succeeded" if state == "replay" else "pending",
            "price": 32,
            "quote": {"page_size": 20},
            "operation_id": "unit-operation",
            "response_body": '{"replayed":true}',
            "response_status": 200,
            "response_type": "application/json",
        }

    def settle(*args):
        calls["settle"].append(1)
        return True

    def run(engine, adapter, settings, claims, body, **kwargs):
        calls["engine"].append(body)
        return b'{"preserved":true}'

    monkeypatch.setattr(search_billing, "_prepare", prepare)
    monkeypatch.setattr(search_billing, "_settle", settle)
    monkeypatch.setattr(contextual, "run", run)
    monkeypatch.setattr(contextual, "release", lambda *args: calls["engine"].append("release"))
    token = issue_token(app.state.settings, "tenant", "source", "owner", 1)
    return app, calls, {"Authorization": "Bearer " + token, "Idempotency-Key": "unit-request-01"}


def phases_from(caplog):
    return [
        json.loads(record.message.split("search_phases ", 1)[1])
        for record in caplog.records
        if record.message.startswith("search_phases ")
    ]


@pytest.mark.parametrize(
    "route,body,status",
    [
        ("/v2/search", {"q": "private-query"}, 200),
        ("/v2/search/facets/more", {"cursor": "private-cursor"}, 200),
        ("/v2/search/contexts/release", {"context": "private-context"}, 204),
    ],
)
def test_v2_correlates_worker_and_partitions_actual_dispatch_without_payloads(
    monkeypatch, caplog, route, body, status
):
    caplog.set_level(logging.INFO, logger="search_platform.requests")
    app, calls, headers = make_app(monkeypatch)
    with TestClient(app) as client:
        response = client.post(route, json=body, headers=headers)
    assert response.status_code == status, response.text
    assert len(calls["engine"]) == 1
    events = phases_from(caplog)
    assert len(events) == 1
    event = events[0]
    assert event["request_id"] == response.headers["x-request-id"]
    assert event["route"] == route and event["worker_pid"] == os.getpid()
    assert event["partition"]["valid"] and event["partition"]["dropped"] == 0
    stages = {entry["stage"] for entry in event["timeline"]}
    assert {"authentication.dispatch", "handler.dispatch", "handler.execution"} <= stages
    assert event["partition"]["reconciliation_error_ms"] <= 0.001
    assert not any(secret in caplog.text for secret in [*body.values(), headers["Authorization"]])


@pytest.mark.parametrize("diagnostics", [False, True])
@pytest.mark.parametrize("state", ["pending", "replay", "denied"])
def test_diagnostics_preserve_billing_size_replay_and_denial(
    monkeypatch, caplog, diagnostics, state
):
    caplog.set_level(logging.INFO, logger="search_platform.requests")
    app, calls, headers = make_app(monkeypatch, diagnostics=diagnostics, state=state)
    with TestClient(app) as client:
        response = client.post("/v2/search", json={"q": "private-query"}, headers=headers)
    assert calls["prepare"] == ["POST /v2/search"]
    if state == "denied":
        assert response.status_code == 402
        assert not calls["engine"] and not calls["settle"]
    else:
        assert response.status_code == 200 and response.headers["x-search-cost-rial"] == "32"
        if state == "replay":
            assert response.json() == {"replayed": True}
            assert not calls["engine"] and not calls["settle"]
        else:
            assert response.json() == {"preserved": True}
            assert calls["engine"][0].size == 20 and calls["settle"] == [1]
    events = phases_from(caplog)
    assert bool(events) == diagnostics
    if diagnostics:
        stages = {entry["stage"] for entry in events[0]["timeline"]}
        assert {"billing_authentication.dispatch", "billing_prepare.execution"} <= stages
        assert ("billing_settle.execution" in stages) == (state == "pending")
