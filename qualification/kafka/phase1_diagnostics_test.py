"""Diagnostic output is bounded, isolated and never includes request secrets."""

import asyncio
import json
import logging
import time

import pytest

from qualification.kafka.phase1_analyze import stages, union_ms
from qualification.kafka.phase1_runtime import (
    MAX_EVENTS,
    TRACE,
    Timeline,
    add_event,
    fingerprint,
    wrap,
)


def test_sql_fingerprint_excludes_literals_and_bind_names():
    a, text = fingerprint("SELECT * FROM x WHERE a='sensitive''value' AND b=%(secret)s")
    b, _ = fingerprint("SELECT * FROM x WHERE a='different' AND b=%(other)s")
    assert a == b
    assert "sensitive" not in text and "secret" not in text


def test_events_are_bounded_and_wrapper_preserves_failure():
    trace = {"start": time.perf_counter(), "events": [], "dropped_events": 0}
    token = TRACE.set(trace)
    try:
        for _ in range(MAX_EVENTS + 5):
            add_event("sample", time.perf_counter())
        assert len(trace["events"]) == MAX_EVENTS and trace["dropped_events"] == 5

        def failing():
            raise ValueError("sentinel")

        with pytest.raises(ValueError, match="sentinel"):
            wrap(failing, "failure")()
        assert trace["dropped_events"] == 6
    finally:
        TRACE.reset(token)
    assert TRACE.get() is None


def test_concurrent_requests_are_correlated_without_payload_or_header_logging(caplog):
    async def scenario():
        async def app(scope, receive, send):
            scope.setdefault("state", {})["request_id"] = scope["test_id"]
            await asyncio.sleep(0)
            add_event("work", time.perf_counter())
            await send({"type": "http.response.start", "status": 200})
            await send({"type": "http.response.body", "body": b"private-response"})

        async def request(identifier):
            async def unused():
                return {"type": "http.request", "body": b"private-request"}

            async def send(message):
                pass

            await Timeline(app)(
                {
                    "type": "http",
                    "path": "/v1/search",
                    "test_id": identifier,
                    "headers": [(b"authorization", b"Bearer private-token")],
                },
                unused,
                send,
            )

        await asyncio.gather(request("a"), request("b"))
        assert TRACE.get() is None

    with caplog.at_level(logging.INFO, logger="phase1"):
        asyncio.run(scenario())
    traces = [json.loads(record.message.split("phase1_trace ")[1]) for record in caplog.records]
    assert {trace["request_id"] for trace in traces} == {"a", "b"}
    assert all(
        [event["name"] for event in trace["events"]]
        == ["work", "response_start", "response_body_sent"]
        for trace in traces
    )
    assert "private" not in caplog.text


def test_nested_spans_do_not_double_count_critical_path():
    events = [
        {"name": "connection_hold", "start_ms": 0, "ms": 40},
        {"name": "sql", "start_ms": 5, "ms": 20},
        {"name": "dbapi_commit", "start_ms": 30, "ms": 10},
        {"name": "opensearch", "start_ms": 50, "ms": 20},
        {"name": "_facets", "start_ms": 45, "ms": 30},
    ]
    result = stages({"events": events, "ms": 100})
    assert result["hold_during_opensearch"] == 0
    assert result["hold_outside_sql_commit"] == 10
    assert result["outside_database_and_engine"] == 40
    assert union_ms(events) == 70


def test_acquisition_overlap_and_sql_outside_hold_are_not_double_counted():
    events = [
        {"name": "checkout_including_pre_ping", "start_ms": 0, "ms": 11},
        {"name": "sql", "start_ms": 2, "ms": 3},
        {"name": "connection_hold", "start_ms": 10, "ms": 20},
        {"name": "sql", "start_ms": 15, "ms": 10},
    ]
    result = stages({"events": events, "ms": 35})
    assert result["acquisition_outside_hold"] == 10
    assert result["hold_outside_sql_commit"] == 10
    assert result["outside_database_and_engine"] == 5


def test_exception_still_emits_trace_and_restores_context(caplog):
    async def scenario():
        async def app(scope, receive, send):
            raise RuntimeError("sentinel")

        with pytest.raises(RuntimeError, match="sentinel"):
            await Timeline(app)({"type": "http", "path": "/v1/search"}, None, None)
        assert TRACE.get() is None

    with caplog.at_level(logging.INFO, logger="phase1"):
        asyncio.run(scenario())
    assert len(caplog.records) == 1
    assert "sentinel" not in caplog.text


def test_disabled_instrumentation_preserves_return_identity():
    value = object()
    assert TRACE.get() is None
    assert wrap(lambda: value, "unused")() is value
