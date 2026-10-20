"""Publish every original cohort gate and resource result without filtering failures."""

import json

from qualification.kafka.phase35_analyze import EVIDENCE


def main():
    analysis = json.loads((EVIDENCE / "analysis.json").read_text())
    lines = [
        "# All Phase 3.5 tenant/query and resource results",
        "",
        "Frozen original aggregate, per-tenant and per-query gates use p95 strictly <400 ms, p99 strictly <800 ms and success >=99%. The full tenant×query distributions and all individual failures are also retained in analysis.json; these intersections are descriptive rather than additional frozen gates.",
        "",
    ]
    for name, result in analysis.items():
        if "summary" not in result:
            lines += [
                f"## {name}",
                "",
                f"Setup/status: {result.get('status')}. {result.get('error')}",
                "",
            ]
            continue
        s = result["summary"]
        lines += [
            f"## {name}",
            "",
            f"{s['catalog_count']} products/tenant; {s['users']} users; {s['successful']}/{s['attempted']} correct; all original gates: {'PASS' if s.get('workload_contract_passed', s['passed']) else 'FAIL'}.",
            "",
            "|Cohort|Attempts|Success %|p50 ms|p95 ms|p99 ms|Matches|Gate|",
            "|---|---:|---:|---:|---:|---:|---|---|",
        ]
        for kind in ("per_tenant", "per_query"):
            for cohort, metrics in result[kind].items():
                d = metrics["operation_ms"]
                lines.append(
                    f"|{cohort}|{metrics['attempts']}|{metrics['success_fraction'] * 100:.2f}|{d['p50']:.1f}|{d['p95']:.1f}|{d['p99']:.1f}|{','.join(metrics['matching_cardinalities'])}|{'PASS' if metrics['passed'] else 'FAIL'}|"
                )
        lines += [
            "",
            "HTTP aggregate p50/p95/p99 ms: "
            + "/".join(f"{s['http_' + p + '_ms']:.1f}" for p in ("p50", "p95", "p99"))
            + ".",
            "",
            "|Service|CPU cores|Throttled s|Throttled periods %|Sampled peak MiB|",
            "|---|---:|---:|---:|---:|",
        ]
        for service, r in result["resources"].items():
            lines.append(
                f"|{service}|{r['cpu_core_equivalents']:.3f}|{r['throttled_seconds']:.3f}|{r['throttled_period_fraction'] * 100:.1f}|{r['peak_memory_bytes'] / 1048576:.1f}|"
            )
        host = result["host"]
        lines += [
            "",
            f"Host CPU busy {host.get('cpu_busy_fraction', 0) * 100:.1f}%; CPU PSI some {host.get('cpu_pressure_some_seconds', 0):.3f}s; swap deltas {host.get('vmstat_delta')}; disk {host.get('sda')}. Raw first/last cgroup CPU/memory/OOM/IO counters and all host samples remain in analysis.json/resources.jsonl.",
            "",
            f"Worker HTTP distribution: {result['worker_request_counts']}; sampled maximum application DB connections: {result['postgres']['max_app_connections']}. Startup identities and actual pool observations remain in analysis.json.",
            "",
        ]
    (EVIDENCE / "cohort-and-resource-tables.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
