"""Real PostgreSQL/V2 route evidence, including the outer billing preparation."""

import json
import logging
import os

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DataError
from test_acceptance import setup as setup
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_indexing import indexing as indexing
from test_projection import projection as projection

from search_platform.infrastructure import query_diagnostics as diagnostics

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


@pytest.fixture(autouse=True)
def enabled_diagnostics(monkeypatch, caplog):
    monkeypatch.delenv("QUERY_DIAGNOSTIC_DIRECTORY", raising=False)
    monkeypatch.setenv("PERFORMANCE_DIAGNOSTICS", "true")
    monkeypatch.setenv("TELEMETRY_TOKEN", "m" * 32)
    caplog.set_level(logging.INFO, logger="search_platform.requests")


def test_full_v2_search_facet_release_sql_and_transactions_are_measured(contextual_fixture, caplog):
    f = contextual_fixture
    caplog.clear()
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    value = first.json()
    more = call(f, "/v2/search/facets/more", {"cursor": value["facets"][0]["more_cursor"]})
    assert more.status_code == 200, more.text
    released = call(f, "/v2/search/contexts/release", {"context": value["context"]["token"]})
    assert released.status_code == 204, released.text
    records = {
        record["request_id"]: record
        for entry in caplog.records
        if entry.message.startswith("search_query_request ")
        for record in [json.loads(entry.message.split("search_query_request ", 1)[1])]
    }
    for response, expected_sql, expected_transactions in (
        (first, 7, 3),
        (more, 7, 3),
        (released, 2, 1),
    ):
        record = records[response.headers["x-request-id"]]
        assert record["sql_count"] == expected_sql
        assert record["transaction_count"] == expected_transactions
        assert record["events_dropped"] == record["templates_dropped"] == 0
        sql = [event for event in record["events"] if event["kind"] == "sql"]
        assert len(sql) == expected_sql
        assert all(event["failed"] is False for event in sql)
        assert all(event["backend_pid"] > 0 and event["duration_ms"] >= 0 for event in sql)
        assert {event["transaction_sequence"] for event in sql} == set(
            range(1, expected_transactions + 1)
        )
        assert all(event["fingerprint"] in record["templates"] for event in sql)
        committed = [
            event
            for event in record["events"]
            if event["kind"] == "commit" and event["transaction_sequence"] is not None
        ]
        assert len(committed) == expected_transactions
        assert (
            sum(event["kind"] == "connection_hold" for event in record["events"])
            == expected_transactions
        )
    first_record = records[first.headers["x-request-id"]]
    templates = " ".join(first_record["templates"].values())
    assert "customer_account" in templates and "customer_billed_tenant" in templates
    assert "prepare_contextual_request" in templates
    serialized = json.dumps(records)
    for secret in (f["tokens"][0], value["context"]["token"], value["next_cursor"]):
        assert secret not in serialized
    proof = f["client"].get("/metrics", headers={"Authorization": "Bearer " + "m" * 32})
    assert proof.status_code == 200
    counters = proof.json()["diagnostics"]
    assert counters["enabled"] is True
    assert counters["captured_requests"] >= 3 and counters["sql_count"] >= 15


def test_real_failed_sql_has_backend_transaction_and_completed_rollback(setup):
    engine = setup["client"].app.state.engine
    with diagnostics.capture(True) as trace, pytest.raises(DataError):
        with engine.begin() as connection:
            connection.execute(text("SELECT 1 / :private_divisor"), {"private_divisor": 0})
    sql = [event for event in trace.events if event["kind"] == "sql"]
    assert len(sql) == 1 and sql[0]["failed"] is True
    assert sql[0]["backend_pid"] > 0 and sql[0]["transaction_sequence"] == 1
    rollbacks = [event for event in trace.events if event["kind"] == "rollback"]
    assert any(event["transaction_sequence"] == 1 and not event["failed"] for event in rollbacks)
    assert engine.pool.checkedout() == 0
    assert "private_divisor" not in json.dumps(trace.snapshot())
