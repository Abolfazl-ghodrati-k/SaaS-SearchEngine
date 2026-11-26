"""Non-overlapping attribution keeps uncovered time and rejects lost events."""

import asyncio
from time import perf_counter

from search_platform.infrastructure.performance import dispatched, measuring, partition, timeline


def test_precedence_counts_nested_calls_once_and_reconciles_wall_time():
    events = [
        {"stage": "handler.execution", "start_ms": 0, "duration_ms": 20},
        {"stage": "sql", "start_ms": 5, "duration_ms": 5},
        {"stage": "opensearch_transport.search", "start_ms": 8, "duration_ms": 7},
        {"stage": "pool_checkout_all", "start_ms": 0, "duration_ms": 8},
    ]
    result = partition(events, 20)
    assert result["valid"]
    assert result["wall_ms"]["sql_external"] == 5
    assert result["wall_ms"]["engine_external"] == 5
    assert result["wall_ms"]["connection_acquisition"] == 5
    assert sum(result["wall_ms"].values()) == 20


def test_unknown_enclosing_spans_cannot_hide_residual_or_dropped_events():
    event = {"stage": "generic", "start_ms": 0, "duration_ms": 100}
    result = partition([event], 100)
    assert result["wall_ms"]["unexplained"] == 100 and not result["valid"]
    assert not partition([], 0.5, dropped=1)["valid"]
    malformed = {"stage": "sql", "start_ms": -1, "duration_ms": 2}
    assert not partition([malformed], 1)["valid"]


def test_dispatch_and_execution_have_separate_nonoverlapping_endpoints():
    with measuring(True, perf_counter()):
        assert asyncio.run(dispatched("handler", lambda: "result")) == "result"
        events = timeline.get()
        queue = next(value for value in events if value["stage"] == "handler.dispatch")
        execution = next(value for value in events if value["stage"] == "handler.execution")
        assert queue["end_ms"] == execution["start_ms"]
        assert queue["duration_ms"] >= 0 and execution["duration_ms"] >= 0
        assert any(value["stage"] == "handler.thread_cpu" for value in events)
