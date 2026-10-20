"""Reproducible analysis of Phase 1 timelines; nested spans never added as totals."""

import gzip
import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-1"


def distribution(values):
    if not values:
        return None
    values = sorted(values)
    return {
        "n": len(values),
        **{
            key: values[max(0, math.ceil(len(values) * q) - 1)]
            for key, q in (("p50", 0.5), ("p95", 0.95), ("p99", 0.99), ("max", 1))
        },
    }


def union_ms(events):
    intervals = sorted((e["start_ms"], e["start_ms"] + e["ms"]) for e in events)
    total, end = 0, 0
    for start, stop in intervals:
        total += max(0, stop - max(end, start))
        end = max(end, stop)
    return total


def intersection_ms(left, right):
    # Union first: nested or repeated spans in either set must not multiply time.
    def merge(events):
        result = []
        for start, stop in sorted((e["start_ms"], e["start_ms"] + e["ms"]) for e in events):
            if result and start <= result[-1][1]:
                result[-1][1] = max(result[-1][1], stop)
            else:
                result.append([start, stop])
        return result

    return sum(max(0, min(b, d) - max(a, c)) for a, b in merge(left) for c, d in merge(right))


def parse_logs(path):
    data = defaultdict(list)
    with gzip.open(path, "rt") as file:
        for line in file:
            for kind in ("trace", "runtime", "identity", "gc", "phases", "cpu"):
                marker = "search_phases " if kind == "phases" else "phase1_" + kind + " "
                if marker in line:
                    data[kind].append(json.loads(line.split(marker, 1)[1]))
    return data


def stages(trace):
    grouped = defaultdict(list)
    for event in trace["events"]:
        grouped[event["name"]].append(event)
    result = {key: sum(e["ms"] for e in values) for key, values in grouped.items()}
    result["http"] = trace["ms"]
    result["opensearch_engine_took"] = sum(
        e.get("engine_took_ms", 0) for e in grouped["opensearch"]
    )
    holds = grouped["connection_hold"]

    def intersection(a, b):
        return max(
            0,
            min(a["start_ms"] + a["ms"], b["start_ms"] + b["ms"])
            - max(a["start_ms"], b["start_ms"]),
        )

    result["hold_during_opensearch"] = sum(
        intersection(h, o) for h in holds for o in grouped["opensearch"]
    )
    result["hold_outside_sql_commit"] = max(
        0,
        union_ms(holds)
        - intersection_ms(
            holds, grouped["sql"] + grouped["dbapi_commit"] + grouped["dbapi_rollback"]
        ),
    )
    result["acquisition_outside_hold"] = union_ms(
        grouped["checkout_including_pre_ping"]
    ) - intersection_ms(grouped["checkout_including_pre_ping"], holds)
    covered = [
        e
        for e in trace["events"]
        if e["name"] in ("checkout_including_pre_ping", "connection_hold", "opensearch")
    ]
    result["outside_database_and_engine"] = max(0, trace["ms"] - union_ms(covered))
    result["thread_work_cpu"] = sum(e.get("thread_cpu_ms", 0) for e in grouped["thread_work"])
    transactions = []
    for body in grouped["transaction_body_until_commit"]:
        end = body["start_ms"] + body["ms"]
        commit = next((e for e in grouped["dbapi_commit"] if e["start_ms"] >= end - 0.01), None)
        if commit is not None:
            transactions.append(commit["start_ms"] + commit["ms"] - body["start_ms"])
    result["transaction_including_commit"] = sum(transactions)
    result["sql_count"] = len(grouped["sql"])
    result["checkout_count"] = len(grouped["checkout_including_pre_ping"])
    return result


def cgroup(text):
    return {
        name: body for name, body in re.findall(r"FILE:([^\n]+)\n(.*?)(?=FILE:|\Z)", text, re.S)
    }


def cpu_stat(text):
    return {key: int(value) for key, value in (line.split() for line in text.splitlines())}


def host_summary(resources):
    if len(resources) < 2:
        return {}
    first, last = resources[0], resources[-1]
    seconds = (last["utc_ns"] - first["utc_ns"]) / 1e9
    a, b = first["host"], last["host"]
    ca = [int(x) for x in a["stat"].splitlines()[0].split()[1:9]]
    cb = [int(x) for x in b["stat"].splitlines()[0].split()[1:9]]
    cpu = [y - x for x, y in zip(ca, cb)]
    total = sum(cpu)
    result = {
        "seconds": seconds,
        "cpu_busy_fraction": 1 - (cpu[3] + cpu[4]) / total,
        "cpu_iowait_fraction": cpu[4] / total,
        "cpu_steal_fraction": cpu[7] / total,
    }

    def pairs(value):
        return {k: int(v) for k, v in (line.split() for line in value.splitlines())}

    va, vb = pairs(a["vmstat"]), pairs(b["vmstat"])
    result["vmstat_delta"] = {k: vb[k] - va[k] for k in ("pswpin", "pswpout", "pgmajfault")}
    for kind in ("cpu", "memory", "io"):
        for level in ("some", "full"):

            def counter(h):
                line = next(
                    line for line in h["pressure/" + kind].splitlines() if line.startswith(level)
                )
                return int(line.split("total=")[1])

            result[kind + "_pressure_" + level + "_seconds"] = (counter(b) - counter(a)) / 1e6

    def disk(h):
        return [
            int(x)
            for x in next(
                line for line in h["diskstats"].splitlines() if line.split()[2] == "sda"
            ).split()[3:]
        ]

    da, db = disk(a), disk(b)
    delta = [y - x for x, y in zip(da, db)]
    result["sda"] = {
        "utilization_fraction": delta[9] / 1000 / seconds,
        "average_read_write_await_ms": (delta[3] + delta[7]) / max(1, delta[0] + delta[4]),
        "completed_read_write_ios": delta[0] + delta[4],
    }
    return result


def analyze(directory):
    report = json.loads((directory / "result.json").read_text())
    if report["status"] != "measured":
        return {"status": report["status"], "error": report.get("error")}
    data = parse_logs(directory / "api.log.gz")
    traces = {t["request_id"]: t for t in data["trace"]}
    load = json.loads((directory / "load.json").read_text())
    requests = [h for s in load["samples"] for h in s["http"]]
    begin_ns = min(datetime.fromisoformat(s["utc"]).timestamp() * 1e9 for s in load["samples"])
    end_ns = max(
        datetime.fromisoformat(s["utc"]).timestamp() * 1e9 + s["operation_ms"] * 1e6
        for s in load["samples"]
    )
    data["runtime"] = [r for r in data["runtime"] if begin_ns + 1e9 <= r["utc_ns"] <= end_ns]
    data["gc"] = [r for r in data["gc"] if begin_ns <= r["utc_ns"] <= end_ns]
    times = {identifier: stages(t) for identifier, t in traces.items()}
    result = {
        "summary": load["summary"],
        "identity": data["identity"],
        "http_correlations": {
            "mode": "full timeline"
            if traces
            else "disabled in light mode; use aggregate_phase_correlations",
            "expected": len(requests),
            "matched": sum(h["request_id"] in traces for h in requests),
        },
        "dropped_events": sum(t["dropped_events"] for t in traces.values()),
        "stages": {},
        "sql": {},
    }
    for kind in ("first_search", "continuation", "release"):
        subset = [
            h
            for h in requests
            if (
                "release"
                if h["kind"] == "release"
                else "continuation"
                if h["page"]
                else "first_search"
            )
            == kind
        ]
        vals = [times[h["request_id"]] for h in subset if h["request_id"] in times]
        result["stages"][kind] = {
            key: distribution([t.get(key, 0) for t in vals])
            for key in sorted({k for t in vals for k in t})
        }
        result["stages"][kind]["sql_count_distribution"] = dict(
            Counter(t["sql_count"] for t in vals)
        )
    result["aggregate_phase_correlations"] = {
        "expected": len(requests),
        "matched": sum(
            h["request_id"] in {p["request_id"] for p in data["phases"]} for h in requests
        ),
    }
    elapsed = (end_ns - begin_ns) / 1e9
    holds = sum(
        sum(e["ms"] for e in t["events"] if e["name"] == "connection_hold") for t in traces.values()
    )
    waits = sum(
        sum(e["ms"] for e in t["events"] if e["name"] == "pool_queue_get") for t in traces.values()
    )
    if not traces:
        holds = sum(p.get("connection_hold_ms", 0) for p in data["phases"])
        waits = sum(p.get("pool_waiting_checkout_ms", 0) for p in data["phases"])
    result["occupancy"] = {
        "method": "timeline hold and queue spans"
        if traces
        else "original aggregate hold and waiting checkout spans",
        "active_operation_seconds": elapsed,
        "mean_busy_connections": holds / 1000 / elapsed,
        "mean_waiting_requests": waits / 1000 / elapsed,
    }
    sql = defaultdict(list)
    for t in traces.values():
        for e in t["events"]:
            if e["name"] == "sql":
                sql[e["fingerprint"]].append(e)
    for digest, events in sql.items():
        result["sql"][digest] = {
            "statement": events[0]["statement"],
            "duration_ms": distribution([e["ms"] for e in events]),
            "thread_cpu_ms": distribution([e["thread_cpu_ms"] for e in events]),
            "rows": dict(Counter(e["rows"] for e in events)),
        }
    result["aggregate_phases"] = {
        k: distribution([r.get(k, 0) for r in data["phases"] if r["route"] == "/v1/search"])
        for k in (
            "http_ms",
            "sql_ms",
            "pool_checkout_ms",
            "pool_waiting_checkout_ms",
            "connection_hold_ms",
            "dbapi_commit_ms",
            "opensearch_ms",
            "pool_waiting_requests_peak",
            "sql_count",
        )
    }
    result["driver_lateness_ms"] = distribution(
        [s["scheduling_lateness_ms"] for s in load["samples"]]
    )
    result["driver_steady_lateness_ms"] = distribution(
        [s["scheduling_lateness_ms"] for s in load["samples"] if s["sequence"] >= report["users"]]
    )
    result["slowest_operations"] = []
    for s in sorted(load["samples"], key=lambda s: s["operation_ms"], reverse=True)[:10]:
        result["slowest_operations"].append(
            {
                **s,
                "server": [
                    {
                        "request_id": h["request_id"],
                        "stages": times.get(h["request_id"]),
                        "trace": traces.get(h["request_id"]),
                    }
                    for h in s["http"]
                ],
            }
        )
    result["runtime"] = {
        "loop_lag_max_ms": distribution([r["loop_lag_max_ms"] for r in data["runtime"]]),
        "thread_borrowed_max": max((r["thread_borrowed"] for r in data["runtime"]), default=0),
        "gc": data["gc"],
    }
    resources = [
        json.loads(line) for line in (directory / "resources.jsonl").read_text().splitlines()
    ]
    resources = [r for r in resources if begin_ns <= r["utc_ns"] <= end_ns]
    result["resource_window"] = {"begin_ns": begin_ns, "end_ns": end_ns, "samples": len(resources)}
    result["host"] = host_summary(resources)
    for operation in result["slowest_operations"]:
        operation_ns = datetime.fromisoformat(operation["utc"]).timestamp() * 1e9
        if resources:
            nearby = min(resources, key=lambda r: abs(r["utc_ns"] - operation_ns))
            operation["nearby_resource_sample"] = {
                "utc_ns": nearby["utc_ns"],
                "distance_from_operation_start_ms": (nearby["utc_ns"] - operation_ns) / 1e6,
                "cpu_pressure": nearby["host"]["pressure/cpu"],
                "memory_pressure": nearby["host"]["pressure/memory"],
                "io_pressure": nearby["host"]["pressure/io"],
                "loadavg": nearby["host"]["loadavg"],
            }

    result["resources"] = {}
    for service in ("api", "postgres", "opensearch", "kafka", "phase1-driver"):
        subset = [
            (r["utc_ns"], cgroup(r["containers"][service]))
            for r in resources
            if service in r["containers"]
        ]
        if len(subset) < 2:
            continue
        first, last = subset[0], subset[-1]
        a, b = cpu_stat(first[1]["cpu.stat"]), cpu_stat(last[1]["cpu.stat"])
        seconds = (last[0] - first[0]) / 1e9
        delta = {k: b[k] - a[k] for k in b}
        result["resources"][service] = {
            "observed_seconds": seconds,
            "cpu_core_equivalents": delta["usage_usec"] / 1e6 / seconds,
            "throttled_seconds": delta.get("throttled_usec", 0) / 1e6,
            "throttled_period_fraction": delta.get("nr_throttled", 0)
            / max(1, delta.get("nr_periods", 0)),
            "peak_memory_bytes": max(int(r["memory.current"]) for _, r in subset),
            "first": first[1],
            "last": last[1],
        }
    observer = []
    for line in (directory / "observer.jsonl").read_text().splitlines():
        if line.startswith('{"utc_ns"'):
            observer.append(json.loads(line))
    observer = [r for r in observer if begin_ns <= r["utc_ns"] <= end_ns]
    states = [state for r in observer for state in r["states"]]
    result["postgres"] = {
        "states": dict(Counter((s["state"] or "") + ":" + (s["wait_event"] or "") for s in states)),
        "blocked_samples": sum(bool(s["blockers"]) for s in states),
        "max_app_connections": max((len(r["states"]) for r in observer), default=0),
        "max_xact_seconds": max((s["xact_seconds"] or 0 for s in states), default=0),
    }
    result["engine_node_samples"] = [r for r in observer if "nodes" in r]
    result["cpu_profiles"] = data["cpu"]
    return result


def main():
    report = {}
    for directory in sorted(EVIDENCE.iterdir()):
        if directory.is_dir() and (directory / "result.json").exists():
            report[directory.name] = analyze(directory)
    (EVIDENCE / "analysis.json").write_text(json.dumps(report, indent=2) + "\n")
    for label, run in report.items():
        s = run.get("summary", {})
        print(
            label,
            s.get("attempted"),
            s.get("operation_p50_ms"),
            s.get("operation_p95_ms"),
            s.get("operation_p99_ms"),
            run.get("http_correlations"),
        )


if __name__ == "__main__":
    main()
