"""Summarize measured latest-image samples without changing their gates."""

import argparse
import json
import math
from collections import Counter

from qualification.kafka.qualify_deferred_after_bootstrap import ROOT


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--diagnostic-label", default="latest81-diagnostic")
    args = parser.parse_args()
    assert args.diagnostic_label.replace("-", "").isalnum()
    base = ROOT / "docs/architecture/kafka-search-migration/evidence/T14"
    diagnostic = base / args.diagnostic_label
    phases = {}
    for line in (diagnostic / "api.log").read_text().splitlines():
        if "search_phases " in line:
            row = json.loads(line.split("search_phases ", 1)[1])
            phases[row["request_id"]] = row
    load = json.loads(next(diagnostic.glob(args.diagnostic_label + "-*.json")).read_text())
    searches = [
        phases[h["request_id"]]
        for sample in load["samples"]
        for h in sample["http"]
        if h["kind"] == "search" and h["request_id"] in phases
    ]
    assert len(searches) == sum(
        h["kind"] == "search" for sample in load["samples"] for h in sample["http"]
    ), "Diagnostic request correlation is incomplete"
    fields = (
        "http_ms",
        "sql_ms",
        "opensearch_ms",
        "transaction_body_ms",
        "transaction_finish_ms",
        "dbapi_commit_ms",
        "dbapi_rollback_ms",
        "dbapi_wait_ms",
        "pool_checkout_ms",
        "connection_hold_ms",
        "pool_waiting_checkout_ms",
        "pool_waiting_requests_peak",
        "sql.admission_ms",
        "sql.authorization_ms",
        "sql.plan_ms",
        "sql.configuration_ms",
    )
    timings = {
        key: {
            "p50": percentile([s.get(key, 0) for s in searches], 0.5),
            "p95": percentile([s.get(key, 0) for s in searches], 0.95),
            "p99": percentile([s.get(key, 0) for s in searches], 0.99),
            "max": max(s.get(key, 0) for s in searches),
        }
        for key in fields
    }
    state_counts = Counter()
    active_counts = Counter()
    for line in (diagnostic / "pg-waits.log").read_text().splitlines():
        if not line.startswith("{"):
            continue
        record = json.loads(line)
        for state in record.get("states", []):
            key = str(
                (state["state"], state["wait_event_type"], state["wait_event"], state["command"])
            )
            state_counts[key] += 1
            if state["state"] != "idle":
                active_counts[key] += 1
    result = {
        "diagnostic_summary": load["summary"],
        "search_request_count": len(searches),
        "nested_phase_timings_ms": timings,
        "slowest_searches": sorted(searches, key=lambda s: s["http_ms"], reverse=True)[:10],
        "postgres_sample_states": dict(state_counts.most_common()),
        "postgres_nonidle_samples": dict(active_counts.most_common()),
        "clean_matrix": [],
    }
    resources = diagnostic / "resource-series.jsonl"
    if resources.exists():
        cpu = {}
        for line in resources.read_text().splitlines():
            start = line.find("{")
            if start < 0:
                continue
            row = json.loads(line[start:])
            cpu.setdefault(row["Name"], []).append(float(row["CPUPerc"].rstrip("%")))
        result["diagnostic_cpu_percent_including_preparation"] = {
            name: {
                "samples": len(values),
                "median": percentile(values, 0.5),
                "p95": percentile(values, 0.95),
                "max": max(values),
            }
            for name, values in cpu.items()
        }
    matrix = base / "latest81-matrix/result.json"
    if matrix.exists():
        result["clean_matrix"] = json.loads(matrix.read_text())["runs"]
    destination = base / (
        "latest81-analysis.json"
        if args.diagnostic_label == "latest81-diagnostic"
        else args.diagnostic_label + "-analysis.json"
    )
    destination.write_text(json.dumps(result, indent=2) + "\n")
    print(
        json.dumps(
            {
                "search_request_count": len(searches),
                "timings": timings,
                "matrix": [r["summary"] for r in result["clean_matrix"]],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
