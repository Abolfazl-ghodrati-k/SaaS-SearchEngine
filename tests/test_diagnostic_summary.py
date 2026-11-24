"""Independent reconstruction of timing slices, including incomplete capture."""

import runpy
from pathlib import Path

import pytest

module = runpy.run_path(str(Path(__file__).parents[1] / "scripts/summarize_diagnostic.py"))
summarize = module["summarize"]


def complete_trace(value):
    events = value["events"]
    return {
        "route": "/v2/search",
        "method": "POST",
        "events_dropped": 0,
        "templates_dropped": 0,
        "templates_truncated": 0,
        "event_count": len(events) + value.get("events_dropped", 0),
        "sql_count": sum(event["kind"] == "sql" for event in events),
        **value,
    }


def test_summary_joins_server_identity_and_preserves_slices_and_overlap():
    samples = [
        {
            "request_id": "client",
            "server_request_id": "server",
            "window_id": "w",
            "cohort": "customer",
            "protected": True,
            "operation": "first_page",
        },
        {
            "request_id": "other",
            "window_id": "w",
            "cohort": "customer",
            "protected": False,
            "operation": "first_page",
        },
    ]
    traces = [
        {
            "request_id": "server",
            "pid": 10,
            "events": [
                {
                    "kind": "sql",
                    "fingerprint": "q",
                    "template": "SELECT ?",
                    "duration_ms": 3,
                    "failed": False,
                },
                {
                    "kind": "sql",
                    "fingerprint": "q",
                    "template": "SELECT ?",
                    "duration_ms": 7,
                    "failed": True,
                },
                {"kind": "connection_hold", "duration_ms": 30},
            ],
        },
        {
            "request_id": "other",
            "pid": 11,
            "events": [
                {
                    "kind": "sql",
                    "fingerprint": "q",
                    "template": "SELECT ?",
                    "duration_ms": 99,
                    "failed": False,
                },
            ],
        },
    ]
    result = summarize(samples, [complete_trace(trace) for trace in traces])
    assert result["complete_capture"]
    protected = next(row for row in result["queries"] if row["protected"])
    assert protected["total_ms"] == 10 and protected["samples"] == 2
    assert protected["calls_per_request"] == 2 and protected["errors"] == 1
    assert protected["sql_elapsed_share"] == 1  # Holding a connection is overlapping time.
    assert protected["p95_ms"] == 7
    assert result["worker_pids"] == [10, 11]


def test_missing_or_dropped_traces_cannot_claim_complete_capture():
    samples = [
        {
            "request_id": "a",
            "window_id": "w",
            "cohort": "operator",
            "protected": False,
            "operation": "first_page",
        }
    ]
    assert not summarize(samples, [])["complete_capture"]
    assert not summarize(
        samples,
        [complete_trace({"request_id": "a", "pid": 2, "events": [], "events_dropped": 1})],
    )["complete_capture"]


def test_duplicate_trace_identity_is_rejected():
    sample = {
        "request_id": "a",
        "window_id": "w",
        "cohort": "operator",
        "protected": False,
        "operation": "first_page",
    }
    trace = complete_trace({"request_id": "a", "pid": 2, "events": []})
    with pytest.raises(ValueError, match="Duplicate query trace"):
        summarize([sample], [trace, trace])


@pytest.fixture
def sample():
    return {
        "request_id": "a",
        "window_id": "w",
        "cohort": "operator",
        "protected": False,
        "operation": "first_page",
        "route": "/v2/search",
        "status_code": 200,
    }


def test_empty_campaign_or_missing_http_identity_cannot_claim_complete_capture(sample):
    assert not summarize([], [])["complete_capture"]
    missing = {**sample, "request_id": None, "server_request_id": None}
    trace = complete_trace({"request_id": "a", "pid": 2, "events": [], "status": 200})
    result = summarize([sample, missing], [trace])
    assert not result["complete_capture"]
    assert result["missing_http_identities"] == result["missing_query_requests"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"route": "/v1/search"},
        {"method": "GET"},
        {"status": 401},
        {"event_count": 1},
        {"sql_count": 1},
        {"events_dropped": -1},
        {"templates_dropped": -1},
    ],
)
def test_mismatched_or_inconsistent_trace_is_rejected(sample, change):
    trace = complete_trace({"request_id": "a", "pid": 2, "events": [], "status": 200})
    with pytest.raises(ValueError):
        summarize([sample], [{**trace, **change}])


@pytest.mark.parametrize(
    "event",
    [
        {"kind": "unexpected", "duration_ms": 1},
        {"kind": "commit", "duration_ms": float("nan")},
        {"kind": "commit", "duration_ms": float("inf")},
        {"kind": "commit", "duration_ms": -1},
        {"kind": "commit", "duration_ms": True},
        {"kind": "sql", "duration_ms": 1},
    ],
)
def test_malformed_event_is_rejected(sample, event):
    trace = complete_trace({"request_id": "a", "pid": 2, "events": [event], "status": 200})
    with pytest.raises(ValueError):
        summarize([sample], [trace])


@pytest.mark.parametrize("template_fields", [{}, {"template": "SELECT ?"}])
def test_missing_or_truncated_template_cannot_claim_complete_capture(sample, template_fields):
    trace = complete_trace(
        {
            "request_id": "a",
            "pid": 2,
            "events": [{"kind": "sql", "duration_ms": 1, "fingerprint": "q", **template_fields}],
            "status": 200,
            "templates_truncated": int(bool(template_fields)),
        }
    )
    result = summarize([sample], [trace])
    assert not result["complete_capture"]
    assert result["truncated_templates"] + result["sql_events_without_templates"] == 1
