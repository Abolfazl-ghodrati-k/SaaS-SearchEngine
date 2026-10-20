"""Retain every cohort and separate capture-off native results from diagnostics."""

import gzip
import json
from collections import Counter
from pathlib import Path

from qualification.kafka import phase35_analyze, phase35_attribution, phase35_cost_map
from qualification.kafka.phase1_analyze import distribution, parse_logs

OUT = (
    Path(__file__).resolve().parents[2]
    / "docs/architecture/kafka-search-migration/evidence/phase-3.7"
)


def main():
    for module in (phase35_analyze, phase35_attribution, phase35_cost_map):
        module.EVIDENCE = OUT
        module.main()
    analysis = json.loads((OUT / "analysis.json").read_text())
    lines = [
        "# Phase 3.7 complete-operation cohorts and resources",
        "",
        "Native rows are capture-off production entrypoint. WAL-detail is a separate diagnostic.",
        "",
    ]
    for label, run in analysis.items():
        if "summary" not in run:
            continue
        lines += [
            f"## {label}",
            "",
            "|Scope|n|p50 ms|p95 ms|p99 ms|Success|Gate|",
            "|---|---:|---:|---:|---:|---:|---|",
        ]
        groups = {"tenant/" + k: v for k, v in run["per_tenant"].items()}
        groups.update({"query/" + k: v for k, v in run["per_query"].items()})
        groups.update(
            {t + "/" + q: v for t, qs in run["per_tenant_query"].items() for q, v in qs.items()}
        )
        for scope, cohort in groups.items():
            d = cohort["operation_ms"]
            lines.append(
                f"|{scope}|{cohort['attempts']}|{d['p50']:.1f}|{d['p95']:.1f}|{d['p99']:.1f}|{cohort['success_fraction']:.3f}|{'PASS' if cohort['passed'] else 'FAIL'}|"
            )
        lines += ["", "|Service|CPU cores|Throttled s|Sampled peak MiB|", "|---|---:|---:|---:|"]
        for service, resource in run["resources"].items():
            lines.append(
                f"|{service}|{resource['cpu_core_equivalents']:.3f}|{resource['throttled_seconds']:.3f}|{resource['peak_memory_bytes'] / 1048576:.1f}|"
            )
        lines += ["", "Host observations: `" + json.dumps(run["host"], sort_keys=True) + "`", ""]
    (OUT / "cohort-and-resource-tables.md").write_text("\n".join(lines) + "\n")
    label = "wal-detail-n5000-u1"
    folder = OUT / label
    traces = {t["request_id"]: t for t in parse_logs(folder / "api.log.gz")["trace"]}
    samples = json.loads((folder / "load.json").read_text())["samples"]
    assert traces and all(t["dropped_events"] == 0 for t in traces.values())
    operations = []
    requests = []
    for sample in samples:
        op = {k: sample[k] for k in ("tenant", "user", "sequence", "case", "utc", "operation_ms")}
        op["requests"] = []
        for http in sample["http"]:
            trace = traces[http["request_id"]]
            engine = [e for e in trace["events"] if e["name"] == "opensearch"]
            facets = [e for e in trace["events"] if e["name"] == "_facets"]
            request = {
                "request_id": trace["request_id"],
                "api_pid": trace["pid"],
                "utc_ns": trace["utc_ns"],
                "http_kind": http["kind"],
                "page": http.get("page"),
                "sql_statements": sum(e["name"] == "sql" for e in trace["events"]),
                "opensearch_requests": len(engine),
                "facet_requests": sum(
                    any(f["start_ms"] <= e["start_ms"] < f["start_ms"] + f["ms"] for f in facets)
                    for e in engine
                ),
                "commit_intervals": [e for e in trace["events"] if e["name"] == "dbapi_commit"],
                "engine_took_ms": sum(e.get("engine_took_ms", 0) for e in engine),
                "exclusive_ms": phase35_cost_map.partition(trace),
            }
            op["requests"].append(request)
            requests.append(request)
        operations.append(op)
    waits = []
    for line in (folder / "observer.jsonl").read_text().splitlines():
        if not line.startswith('{"utc_ns"'):
            continue
        row = json.loads(line)
        waits += [
            {"utc_ns": row["utc_ns"], **s}
            for s in row["states"]
            if s["wait_event"] in ("WalSync", "WalWrite")
        ]
    deltas = {}
    for name in analysis:
        a = json.loads((OUT / f"before-{name}-postgres.json").read_text())
        b = json.loads((OUT / f"after-{name}-postgres.json").read_text())
        row = {"start_utc": a["utc"], "end_utc": b["utc"]}
        for view in ("wal", "checkpointer", "bgwriter", "database"):
            assert a[view].get("stats_reset") == b[view].get("stats_reset")
            row[view] = {
                k: v - a[view][k]
                for k, v in b[view].items()
                if type(v) in (int, float) and type(a[view].get(k)) in (int, float)
            }
        deltas[name] = row
    with gzip.open(folder / "api.log.gz", "rt") as log:
        slow_lines = [line.strip() for line in log if "slow_search " in line]
    report = {
        "operations": operations,
        "http_requests_correlated": len(requests),
        "commit_envelopes_ms": distribution(
            [e["ms"] for r in requests for e in r["commit_intervals"]]
        ),
        "pagination_sql_counts": dict(
            Counter(
                sum(r["sql_statements"] for r in o["requests"])
                for o in operations
                if o["case"] == "pagination"
            )
        ),
        "pagination_engine_counts": dict(
            Counter(
                sum(r["opensearch_requests"] for r in o["requests"])
                for o in operations
                if o["case"] == "pagination"
            )
        ),
        "wal_wait_samples": waits,
        "bounding_deltas": deltas,
        "slow_capture_records": slow_lines,
        "limitations": "Separate diagnostic, not capacity comparison. Commit envelopes include client scheduling and ACK. Fast traces do not uniquely join backend PIDs; sampled waits cannot establish continuous wait duration. Cumulative deltas include startup/health/observer/background work. No per-request WAL-byte or physical-cause claim.",
    }
    (OUT / "wal-diagnosis.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
