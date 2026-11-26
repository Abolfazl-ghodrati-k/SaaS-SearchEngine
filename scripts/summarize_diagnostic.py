"""Join redacted HTTP samples with V2 SQL events and derive reproducible tables."""

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

OPERATION_ROUTES = {
    "first_page": "/v2/search",
    "hit_continuation": "/v2/search",
    "facet_continuation": "/v2/search/facets/more",
    "context_release": "/v2/search/contexts/release",
}
EVENT_KINDS = {"sql", "pool_acquire", "connection_hold", "commit", "rollback"}


def trace_counter(trace: dict[str, Any], name: str) -> int:
    value = trace.get(name)
    if type(value) is not int or value < 0:
        raise ValueError("Invalid or missing diagnostic counter")
    return value


def validate_trace(trace: dict[str, Any], sample: dict[str, Any]) -> None:
    operation = sample.get("operation")
    expected_route = OPERATION_ROUTES.get(operation) if isinstance(operation, str) else None
    if (
        expected_route is None
        or sample.get("route", expected_route) != expected_route
        or trace.get("route") != expected_route
        or trace.get("method") != "POST"
        or ("status_code" in sample and trace.get("status") != sample["status_code"])
    ):
        raise ValueError("Query trace does not match HTTP request route, method, or status")
    events = trace.get("events")
    if not isinstance(events, list):
        raise ValueError("Invalid diagnostic events")
    dropped = trace_counter(trace, "events_dropped")
    if trace_counter(trace, "event_count") != len(events) + dropped:
        raise ValueError("Inconsistent diagnostic event count")
    sql_events = 0
    for event in events:
        if not isinstance(event, dict) or event.get("kind") not in EVENT_KINDS:
            raise ValueError("Invalid diagnostic event kind")
        duration = event.get("duration_ms")
        if (
            not isinstance(duration, (int, float))
            or isinstance(duration, bool)
            or not math.isfinite(duration)
            or duration < 0
        ):
            raise ValueError("Invalid diagnostic duration")
        if event["kind"] == "sql":
            sql_events += 1
            if not isinstance(event.get("fingerprint"), str) or not event["fingerprint"]:
                raise ValueError("Invalid diagnostic SQL fingerprint")
    if not sql_events <= trace_counter(trace, "sql_count") <= sql_events + dropped:
        raise ValueError("Inconsistent diagnostic SQL count")


def distribution(values: list[float]) -> dict[str, float | int | None]:
    ordered = sorted(values)
    if not ordered:
        return {
            "samples": 0,
            "total_ms": 0.0,
            "mean_ms": None,
            "p50_ms": None,
            "p95_ms": None,
            "p99_ms": None,
            "max_ms": None,
        }

    def percentile(fraction: float) -> float:
        return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)]

    return {
        "samples": len(ordered),
        "total_ms": sum(ordered),
        "mean_ms": sum(ordered) / len(ordered),
        "p50_ms": percentile(0.50),
        "p95_ms": percentile(0.95),
        "p99_ms": percentile(0.99),
        "max_ms": ordered[-1],
    }


def query_records(path: Path) -> list[dict[str, Any]]:
    if path.is_dir():
        records = []
        for file in sorted(path.glob("queries-*.jsonl")):
            records.extend(query_records(file))
        return records
    records = []
    for line in path.read_text().splitlines():
        _, marker, payload = line.partition("search_query_request ")
        if marker:
            records.append(json.loads(payload))
        elif line.lstrip().startswith("{"):
            value = json.loads(line)
            if "events" in value and "request_id" in value:
                records.append(value)
    return records


def summarize(samples: list[dict[str, Any]], traces: list[dict[str, Any]]) -> dict[str, Any]:
    requests = {}
    missing_http_identities = 0
    for sample in samples:
        identifier = sample.get("server_request_id") or sample.get("request_id")
        if identifier:
            if not isinstance(identifier, str):
                raise ValueError("Invalid HTTP request identity")
            if identifier in requests:
                raise ValueError("Duplicate HTTP request identity")
            requests[identifier] = sample
        else:
            missing_http_identities += 1

    query_groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    phase_groups: dict[tuple[Any, ...], list[float]] = defaultdict(list)
    class_requests: dict[tuple[Any, ...], int] = defaultdict(int)
    class_sql_ms: dict[tuple[Any, ...], float] = defaultdict(float)
    seen = set()
    workers = set()
    dropped = 0
    truncated = 0
    missing_templates = 0
    unmatched_traces = 0
    for trace in traces:
        identifier = trace["request_id"]
        if identifier not in requests:
            unmatched_traces += 1
            continue
        if identifier in seen:
            raise ValueError("Duplicate query trace for one HTTP request")
        seen.add(identifier)
        sample = requests[identifier]
        validate_trace(trace, sample)
        group = (
            sample["window_id"],
            sample["cohort"],
            bool(sample["protected"]),
            sample["operation"],
        )
        class_requests[group] += 1
        workers.add(trace["pid"])
        dropped += trace_counter(trace, "events_dropped") + trace_counter(
            trace, "templates_dropped"
        )
        truncated += trace_counter(trace, "templates_truncated")
        for event in trace["events"]:
            duration = float(event["duration_ms"])
            if event["kind"] == "sql":
                template = event.get("template") or trace.get("templates", {}).get(
                    event["fingerprint"]
                )
                if not isinstance(template, str) or not template:
                    missing_templates += 1
                    template = "[template not retained]"
                query_groups[(*group, event["fingerprint"])].append(
                    {
                        **event,
                        "template": template,
                    }
                )
                class_sql_ms[group] += duration
            else:
                phase_groups[(*group, event["kind"])].append(duration)

    query_rows = []
    for key, events in sorted(query_groups.items()):
        group = key[:-1]
        durations = [float(event["duration_ms"]) for event in events]
        stats = distribution(durations)
        query_rows.append(
            {
                "window_id": key[0],
                "cohort": key[1],
                "protected": key[2],
                "operation": key[3],
                "fingerprint": key[4],
                "template": events[0]["template"],
                "requests": class_requests[group],
                "calls_per_request": len(events) / class_requests[group],
                "errors": sum(bool(event.get("failed")) for event in events),
                "sql_elapsed_share": (
                    sum(durations) / class_sql_ms[group] if class_sql_ms[group] else None
                ),
                **stats,
            }
        )
    phase_rows = [
        {
            "window_id": key[0],
            "cohort": key[1],
            "protected": key[2],
            "operation": key[3],
            "kind": key[4],
            **distribution(values),
        }
        for key, values in sorted(phase_groups.items())
    ]
    return {
        "schema_version": 1,
        "percentile_method": "nearest rank; no phase percentile sums",
        "timing_boundary": "driver elapsed; connection hold overlaps SQL and commit",
        "http_requests": len(samples),
        "correlated_requests": len(seen),
        "missing_http_identities": missing_http_identities,
        "missing_query_requests": len(requests.keys() - seen) + missing_http_identities,
        "unmatched_query_traces": unmatched_traces,
        "worker_pids": sorted(workers),
        "dropped_events_or_templates": dropped,
        "truncated_templates": truncated,
        "sql_events_without_templates": missing_templates,
        "complete_capture": (
            bool(samples)
            and len(seen) == len(samples)
            and dropped == 0
            and truncated == 0
            and missing_templates == 0
        ),
        "queries": query_rows,
        "phases": phase_rows,
    }


def render(result: dict[str, Any]) -> str:
    lines = [
        "# Measured query timings",
        "",
        result["timing_boundary"],
        "",
        f"Correlated requests: {result['correlated_requests']}/{result['http_requests']}; "
        f"dropped events/templates: {result['dropped_events_or_templates']}.",
        "",
        "Percentiles use nearest rank. Low sample counts limit tail estimates.",
        "",
        "| Window / cohort / class / operation | Query | Calls/request | N | Mean ms | "
        "p50 ms | p95 ms | p99 ms | Max ms | Errors |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in result["queries"]:
        context = (
            f"{row['window_id']} / {row['cohort']} / "
            f"{'protected' if row['protected'] else 'ordinary'} / {row['operation']}"
        )
        name = row["template"].replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {context} | `{name}` | {row['calls_per_request']:.2f} | "
            f"{row['samples']} | {row['mean_ms']:.3f} | {row['p50_ms']:.3f} | "
            f"{row['p95_ms']:.3f} | {row['p99_ms']:.3f} | "
            f"{row['max_ms']:.3f} | {row['errors']} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--http-samples", required=True, type=Path)
    parser.add_argument("--query-log", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    samples = [json.loads(line) for line in args.http_samples.read_text().splitlines() if line]
    result = summarize(samples, query_records(args.query_log))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "query-summary.json").write_text(json.dumps(result, indent=2) + "\n")
    (args.output / "QUERY_TIMINGS.md").write_text(render(result))


if __name__ == "__main__":
    main()
