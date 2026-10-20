"""Generate comparison tables from retained evidence; never drops failed runs."""

import json
from collections import Counter, defaultdict
from pathlib import Path

from qualification.kafka.phase1_analyze import distribution, parse_logs, stages

EVIDENCE = (
    Path(__file__).resolve().parents[2]
    / "docs/architecture/kafka-search-migration/evidence/phase-2"
)


def number(value):
    return "—" if value is None else f"{value:,.1f}"


def main():
    analysis = json.loads((EVIDENCE / "analysis.json").read_text())
    counts = {}
    lines = [
        "# Generated Phase 2 results",
        "",
        "## Complete logical operations",
        "",
        "|Run|Users|Correct/attempted|Ops/s|p50 ms|p95 ms|p99 ms|Frozen gates|",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for name, run in analysis.items():
        if "summary" not in run:
            lines.append(f"|{name}|—|no load|—|—|—|—|{run.get('status')}|")
            continue
        summary = run["summary"]
        lines.append(
            f"|{name}|{summary['users']}|{summary['successful']}/{summary['attempted']}|{summary['successful_operations_per_second']:.2f}|{number(summary['operation_p50_ms'])}|{number(summary['operation_p95_ms'])}|{number(summary['operation_p99_ms'])}|{'PASS' if summary['passed'] else 'FAIL'}|"
        )
        data = parse_logs(EVIDENCE / name / "api.log.gz")
        load = json.loads((EVIDENCE / name / "load.json").read_text())
        lookup = {h["request_id"]: h for sample in load["samples"] for h in sample["http"]}
        kinds = defaultdict(list)
        for phase in data["phases"]:
            http = lookup.get(phase["request_id"])
            if http is not None:
                kind = (
                    "release"
                    if http["kind"] == "release"
                    else "continuation"
                    if http["page"]
                    else "first_search"
                )
                kinds[kind].append(phase)
        counts[name] = {
            kind: {
                "sql_count": dict(Counter(int(p.get("sql_count", 0)) for p in values)),
                "checkouts": dict(Counter(int(p.get("connection_hold_count", 0)) for p in values)),
                "engine_connection_overlap_count": sum(
                    p.get("opensearch_with_connection_count", 0) for p in values
                ),
                **{
                    metric: distribution([p[metric] for p in values if metric in p])
                    for metric in (
                        "http_ms",
                        "sql_ms",
                        "connection_hold_ms",
                        "pool_waiting_checkout_ms",
                        "registry_verification_ms",
                        "artifact_response_ms",
                        "query_construction_ms",
                        "opensearch_ms",
                    )
                },
            }
            for kind, values in kinds.items()
        }
    lines += [
        "",
        "## Search HTTP aggregate stages",
        "",
        "Light waiting-checkout includes pre-ping/readiness; it is not pure queue time. Detailed runs are separate attribution samples.",
        "",
        "|Run|SQL p50/p95|Hold p50/p95|Waiting checkout p50/p95|Adapter p50/p95|API CPU cores|API throttled s|API peak MiB|Host CPU PSI some s|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, run in analysis.items():
        if "summary" not in run:
            continue
        phases = run["aggregate_phases"]
        resources = run.get("resources", {}).get("api", {})

        def pair(metric):
            d = phases.get(metric)
            return "—" if not d else number(d["p50"]) + "/" + number(d["p95"])

        host = run.get("host", {})
        peak_memory = resources.get("peak_memory_bytes")
        lines.append(
            f"|{name}|{pair('sql_ms')}|{pair('connection_hold_ms')}|{pair('pool_waiting_checkout_ms')}|{pair('opensearch_ms')}|{number(resources.get('cpu_core_equivalents'))}|{number(resources.get('throttled_seconds'))}|{number(None if peak_memory is None else peak_memory / 1048576)}|{number(host.get('cpu_pressure_some_seconds'))}|"
        )
    lines += [
        "",
        "## Host resource validity",
        "",
        "|Run|CPU busy %|CPU PSI some s|Memory PSI full s|I/O PSI full s|Swap-in/out pages|",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, run in analysis.items():
        if "summary" not in run:
            continue
        host = run.get("host", {})
        swap = host.get("vmstat_delta", {})
        cpu_busy = host.get("cpu_busy_fraction")
        lines.append(
            f"|{name}|{number(None if cpu_busy is None else cpu_busy * 100)}|{number(host.get('cpu_pressure_some_seconds'))}|{number(host.get('memory_pressure_full_seconds'))}|{number(host.get('io_pressure_full_seconds'))}|{swap.get('pswpin', '—')}/{swap.get('pswpout', '—')}|"
        )
    for suffix, comparison in (("", "primary"), ("-r2", "repeat")):
        baseline = analysis.get("baseline2-u15" + suffix, {}).get("summary")
        optimized = analysis.get("optimized-u15" + suffix, {}).get("summary")
        if not baseline or not optimized:
            continue
        for key, title in [("cases", "query"), ("per_tenant", "tenant")]:
            lines += [
                "",
                f"## Fifteen-user {comparison} per-{title} comparison",
                "",
                f"|{title.title()}|Baseline n|Baseline p95/p99 ms|Optimized n|Optimized p95/p99 ms|",
                "|---|---:|---:|---:|---:|",
            ]
            for name, b in baseline[key].items():
                o = optimized[key][name]
                lines.append(
                    f"|{name}|{b['operations']}|{number(b['p95_ms'])}/{number(b['p99_ms'])}|{o['operations']}|{number(o['p95_ms'])}/{number(o['p99_ms'])}|"
                )
    detailed = {}
    for name in ("baseline-full-u15", "optimized-full-u15"):
        if name not in analysis or "summary" not in analysis[name]:
            continue
        data = parse_logs(EVIDENCE / name / "api.log.gz")
        first = []
        committed = []
        cursor = []
        cursor_by_kind = defaultdict(list)
        missing_commit = 0
        load = json.loads((EVIDENCE / name / "load.json").read_text())
        lookup = {h["request_id"]: h for sample in load["samples"] for h in sample["http"]}
        for trace in data["trace"]:
            http = lookup.get(trace["request_id"])
            if trace["route"] != "/v1/search" or http is None:
                continue
            transactions = sorted(
                (e for e in trace["events"] if e["name"] == "transaction_body_until_commit"),
                key=lambda e: e["start_ms"],
            )
            if len(transactions) != 2:
                continue
            final = transactions[-1]
            sql = [
                e
                for e in trace["events"]
                if e["name"] == "sql"
                and e["start_ms"] >= final["start_ms"]
                and e["start_ms"] < final["start_ms"] + final["ms"]
            ]
            start = next(
                (
                    e
                    for e in sql
                    if "pg_advisory_xact_lock" in e["statement"].lower()
                    or "persist_indexed_cursor" in e["statement"].lower()
                    or "insert into platform.indexed_search_boundary" in e["statement"].lower()
                ),
                None,
            )
            end = final["start_ms"] + final["ms"]
            commit = next(
                (
                    e
                    for e in trace["events"]
                    if e["name"] == "dbapi_commit" and e["start_ms"] >= end - 0.01
                ),
                None,
            )
            first.append(final["ms"])
            if commit is None:
                missing_commit += 1
                continue
            acknowledged = commit["start_ms"] + commit["ms"]
            if start:
                duration = acknowledged - start["start_ms"]
                cursor.append(duration)
                cursor_by_kind["continuation" if http["page"] else "creation"].append(duration)
            committed.append(acknowledged - final["start_ms"])
        detailed[name] = {
            "final_transaction_body_ms": distribution(first),
            "final_transaction_to_commit_ack_ms": distribution(committed),
            "cursor_mutation_to_commit_ack_ms": distribution(cursor),
            "cursor_mutation_to_commit_ack_by_kind_ms": {
                kind: distribution(values) for kind, values in cursor_by_kind.items()
            },
            "missing_commit_events": missing_commit,
            "hold_during_engine_ms": distribution(
                [stages(t)["hold_during_opensearch"] for t in data["trace"]]
            ),
        }
    (EVIDENCE / "counts-and-stages.json").write_text(
        json.dumps({"by_request_kind": counts, "detailed_final_transaction": detailed}, indent=2)
        + "\n"
    )
    (EVIDENCE / "measurement-tables.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
