"""Correlate retained HTTP requests with payload-free server phase evidence."""

import argparse
import json
import math
from pathlib import Path


def stats(values):
    ordered = sorted(values)
    return {
        "samples": len(ordered),
        **{
            name: ordered[max(0, math.ceil(len(ordered) * p) - 1)] if ordered else None
            for name, p in (("p50", 0.5), ("p95", 0.95), ("p99", 0.99), ("maximum", 1))
        },
    }


def summarize(rows):
    keys = sorted(
        {
            key
            for row in rows
            for key, value in row.items()
            if type(value) in (int, float) and key not in ("status", "client_status")
        }
    )
    return {
        "requests": len(rows),
        "metrics": {key: stats([row[key] for row in rows if key in row]) for key in keys},
        "connection_hold_minus_sql_and_engine_ms": stats(
            [
                max(
                    0,
                    row["connection_hold_ms"]
                    - row.get("sql_ms", 0)
                    - row.get("opensearch_with_connection_ms", 0),
                )
                for row in rows
                if "connection_hold_ms" in row
            ]
        ),
        "http_minus_handler_ms": stats(
            [max(0, row["http_ms"] - row["handler_ms"]) for row in rows if "handler_ms" in row]
        ),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--load", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    assert not args.output.exists()
    records = [
        json.loads(line.split("search_phases ", 1)[1])
        for line in args.log.read_text().splitlines()
        if "search_phases " in line
    ]
    load_samples = json.loads(args.load.read_text())["samples"]
    requests = {
        h["request_id"]: {
            "case": s["case"],
            "tenant": s["tenant"],
            "client_status": h["status"],
            "client_http_ms": h["ms"],
            "kind": "release"
            if h["kind"] == "release"
            else "continuation"
            if h["page"]
            else "first_search",
        }
        for s in load_samples
        for h in s["http"]
        if h.get("request_id")
    }
    matched = [{**r, **requests[r["request_id"]]} for r in records if r["request_id"] in requests]
    missing = sorted(set(requests) - {r["request_id"] for r in records})
    groups = {}
    for key in ("all", "first_search", "continuation", "release"):
        rows = matched if key == "all" else [r for r in matched if r["kind"] == key]
        groups[key] = summarize(rows)
    report = {
        "matched_requests": len(matched),
        "correlation_available": bool(requests),
        "server_phase_records": len(records),
        "client_responses_without_request_id": sum(
            not h.get("request_id") and isinstance(h.get("status"), int)
            for sample in load_samples
            for h in sample["http"]
        ),
        "client_responses_with_request_id": len(requests),
        "missing_server_phase_ids": missing,
        "unmatched_server_requests": len(records) - len(matched),
        "groups": groups,
        "by_case_and_kind": {
            case: {
                kind: summarize([r for r in matched if r["case"] == case and r["kind"] == kind])
                for kind in ("first_search", "continuation", "release")
            }
            for case in sorted({r["case"] for r in requests.values()})
        },
        "by_client_status": {
            str(status): summarize([r for r in matched if r["client_status"] == status])
            for status in sorted({r["client_status"] for r in matched}, key=str)
        },
        "scope": "HTTP ID correlation; failed server requests retained. Timers overlap and must not be added. Hold-minus-SQL/engine is a residual including Python, commit/rollback and uninstrumented work; http-minus-handler includes scheduling/middleware, not a direct event-loop delay measurement. Absent diagnostics remain unavailable, not zero.",
        "requests": matched,
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print({k: v for k, v in report.items() if k not in ("groups", "requests", "scope")})


if __name__ == "__main__":
    main()
