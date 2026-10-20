"""Finalize the report only from completed preserved measurements and checks."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.7"
REPORT = (
    ROOT / "docs/architecture/kafka-search-migration/performance/PHASE-3.7-FINAL-QUALIFICATION.md"
)


def main():
    analysis = json.loads((OUT / "analysis.json").read_text())
    wal = json.loads((OUT / "wal-diagnosis.json").read_text())
    assert json.loads((OUT / "final-verification.json").read_text())["passed"]
    checks = ["focused-tests", "ruff", "format", "mypy", "migration-heads"]
    assert all(json.loads((OUT / (c + "-result.json")).read_text())["exit"] == 0 for c in checks)
    assert len(analysis) == 5 and all(
        r["summary"]["success_fraction"] == 1 for r in analysis.values()
    )
    native = [n for n in analysis if n.startswith("native-")]
    full_failure = not analysis["native-n5000-u15"]["summary"]["passed"]
    assert full_failure, "Reassess the written qualification status if measured gates change"
    focus = next(
        line
        for line in reversed((OUT / "focused-tests.log").read_text().splitlines())
        if re.search(r"\d+ passed", line)
    )
    text = REPORT.read_text()
    text = text.replace(
        "Final measurements and regression results are being collected; this draft does not declare completion or a new PASS.",
        "**ENGINEERING COMPLETE — PERFORMANCE FAIL.** Correctness/security gates pass for the selected unchanged implementation; commercial performance readiness remains unqualified. No Phase 4 implementation began.",
    )
    text = text.replace(
        "Engineering status: IN_PROGRESS pending final checks/checkpoint. Historical correctness/security full-suite qualification is retained through verified exact source identity; a fresh focused gate follows the final performance windows. Original performance qualification remains FAILED until the new complete-operation and every required cohort gate are evaluated. The unresolved historical PostgreSQL WAL durability tail remains a release risk.",
        f"Engineering: **COMPLETE** after the bounded investigation, final gates, preservation audit and local checkpoint. Correctness/security: **PASS** for unchanged selected source, with fresh focused/static checks and historical full-suite reuse explicitly distinguished. Performance: **FAIL**. Native measurements completed **{sum(analysis[n]['summary']['successful'] for n in native)}/{sum(analysis[n]['summary']['attempted'] for n in native)}** correct operations; the separate WAL diagnostic completed **{analysis['wal-detail-n5000-u1']['summary']['successful']}** correctly. The unresolved historical PostgreSQL WAL durability tail remains a release risk. Next milestone is Phase 4 architecture review using the dependency handoff, not a commercial certification.",
    )

    def section(letter, body):
        nonlocal text
        pattern = rf"(## {letter}\. [^\n]+\n).*?(?=\n## [A-Q]\. |\Z)"
        text = re.sub(pattern, lambda m: m.group(1) + "\n" + body.strip() + "\n", text, flags=re.S)

    def table(names):
        lines = [
            "|Run|Seconds|Correct/attempted|Ops/s|p50 ms|p95 ms|p99 ms|All original gates|",
            "|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for n in names:
            s = analysis[n]["summary"]
            lines.append(
                f"|{n}|{s['scheduled_seconds']}|{s['successful']}/{s['attempted']}|{s['successful_operations_per_second']:.2f}|{s['operation_p50_ms']:.1f}|{s['operation_p95_ms']:.1f}|{s['operation_p99_ms']:.1f}|{'PASS' if s['passed'] else 'FAIL'}|"
            )
        return "\n".join(lines)

    n = "native-n5000-u15"
    section(
        "H",
        table([n])
        + "\n\nNative production entrypoint, capture off, 120 seconds, original three eligible5K tenants/five cases/one-second think time and authenticated releases. Every query/tenant/tenant×query gate and every sample is preserved in [cohort/resource tables](../evidence/phase-3.7/cohort-and-resource-tables.md), [analysis](../evidence/phase-3.7/analysis.json) and the raw run. This is a selected-source status measurement, not a matched source regression comparison.\n\n"
        + "\n".join(
            ["|Query|Operations|p95 ms|p99 ms|Gate|", "|---|---:|---:|---:|---|"]
            + [
                f"|{q}|{c['attempts']}|{c['operation_ms']['p95']:.1f}|{c['operation_ms']['p99']:.1f}|{'PASS' if c['passed'] else 'FAIL'}|"
                for q, c in analysis[n]["per_query"].items()
            ]
        )
        + "\n\nFirst/continuation/release HTTP distributions are separate in the raw summary and analysis. Native internal SQL, commit, engine-took and pool-wait spans are unavailable, not zero. Detailed values come only from the separate diagnostic below.",
    )
    resource_lines = [
        "",
        "|Service|Mean CPU cores|Throttled seconds|Sampled peak MiB|",
        "|---|---:|---:|---:|",
    ]
    for service, r in analysis[n]["resources"].items():
        resource_lines.append(
            f"|{service}|{r['cpu_core_equivalents']:.3f}|{r['throttled_seconds']:.3f}|{r['peak_memory_bytes'] / 1048576:.1f}|"
        )
    text = text.replace(
        "Detailed values come only from the separate diagnostic below.",
        "Detailed values come only from the separate diagnostic below.\n\n"
        + "\n".join(resource_lines)
        + "\n\nResource values are sampled-window observations, not reservations or worst-case capacity guarantees. CPU throttling and host PSI are retained; this unchanged-source/unpaired measurement cannot establish a precise cause for the difference from historical windows.",
    )
    section(
        "I",
        table(["native-n500-u1", "native-n500-u5", "native-n500-u15"])
        + "\n\nExisting eligible500-product-per-tenant fixture, native production entrypoint/capture off, 60 seconds each. Aggregate-only success cannot replace the full cohort gate; the five-user run fails a required cohort despite aggregate306.2/471.0ms. All cohorts and raw samples remain in the linked tables. Historical Phase3.5 final500/u1 p95/p99 was203.6/1168.0ms (repeat187.1/280.1ms, still cohortFAIL), u5 was222.6/334.7ms PASS, u15 was543.2/812.9ms FAIL. These are unpaired windows and different durations; no causal speedup/regression or stable per-cohort tail claim follows. No new paired campaign is justified without a source change or a concrete new hypothesis.",
    )
    section(
        "L",
        "**ENGINEERING COMPLETE — PERFORMANCE FAIL.** Fresh5K/15-user complete-operation p95 and p99 fail the original400/800ms limits, as do required query/tenant cohorts. Success and correctness remain100% in these bounded windows.500/u1 passes,500/u5 and500/u15 fail the full original gates. There is no replacement500ms criterion. Best selected configuration remains historically tested31379c6, schema0083, two workers×pool3, overflow0 and unchanged quotas. No alternate configuration or untested rebuild is promoted.\n\nThe bounded engineering campaign is closed. Correctness/security qualification, engineering completion, unresolved storage risk and product readiness are separate: commercial performance readiness remains **NOT QUALIFIED**. Phase4 architecture may proceed with this risk recorded, but no routing/database implementation is part of this phase.",
    )
    section(
        "N",
        f"Fresh focused selected-source result: **{focus.strip()}**, exit0. Exact command, image/environment, elapsed time, warnings and output are in [focused result](../evidence/phase-3.7/focused-tests-result.json), `focused-configuration.json` and `focused-tests.log`. This is the established focused probe role, not a full-suite runner. No production/shared-test changes were retained, so a fresh full suite is not required; historical **1337passed/3skipped/16warnings/exit0** from the established isolated full-suite roles is reused. It is not represented as a fresh run. All364 source/test/migration paths match the selected immutable image; exact image identity retains the tested dependency runtime, and unchanged lock/build inputs are separately hashed in `build-runtime-inputs.json`.\n\nFresh Ruff source/tests/migrations/newhelpers PASS, Ruff format PASS, strict mypy PASS and Alembic head0083 PASS. Exact commands/results/logs: `ruff-result.json`, `format-result.json`, `mypy-result.json`, `migration-heads-result.json`. No schema change needed a new migration round-trip. The historical full-suite isolated Compose roles remain the required replay harness if future production/shared contracts change; no under-resourced focused-probe full suite was run.",
    )
    text = text.replace(
        "Fresh focused results, including the 17-statement/five-transaction complete operation and failure cleanup, will be recorded below.",
        "Fresh focused tests pass, including the17-statement/five-transaction complete-operation contract and failure cleanup. See N for exact counts/commands; the historical full suite is explicitly reused.",
    )
    commits = wal["commit_envelopes_ms"]
    detail = analysis["wal-detail-n5000-u1"]
    text = text.replace(
        "No durability setting or required transaction boundary is changed.",
        "No durability setting or required transaction boundary is changed.\n\nFresh diagnostic: "
        + f"{detail['summary']['successful']}/{detail['summary']['attempted']} correct operations; {wal['http_requests_correlated']} correlated HTTP requests; commit p50/p95/max {commits['p50']:.2f}/{commits['p95']:.2f}/{commits['max']:.2f}ms; {len(wal['wal_wait_samples'])} sampled WalSync/WalWrite states; {len(wal['slow_capture_records'])} threshold capture records. "
        + "[WAL diagnosis](../evidence/phase-3.7/wal-diagnosis.json) retains every operation/request, API PID, commit interval, request counts and bounding WAL/checkpointer deltas. Sampled waits and commit envelopes do not establish a physical storage cause. Multi-second operation/commit observations must be read from these retained values; absence in a short run is non-reproduction, not a fix.",
    )
    section(
        "Q",
        "Starting worktree was clean on main. The final audit confirms preserved original ledger prefixes, unchanged production/shared-test/build/runtime inputs, retained catalog/head/work/config/generation inventories,10forced-RLS tables, schema0083, zero sessions/leases/other client transactions and only the original three healthy services running. The scoped known-secret/JWT/private-key scan found no matches; it is not proof against unknown secret formats.\n\nReviewed new helpers, report/handoff, appended ledgers and sanitized evidence are checkpointed locally. `evidence/phase-3.7/checkpoint-paths.json` records exact staged paths; `closing-checkpoint.json` records the resulting implementation/evidence commit SHA and final source identity. The later closing-record commit is discoverable with `git log` and reported to the user; a commit cannot embed its own SHA. No push, branch switch, reset, blind staging, historical evidence deletion or retained fixture repair occurred. Private environments, token-bearing fixture state, `.runtime`, caches and customer payloads remain excluded.",
    )
    REPORT.write_text(text)


if __name__ == "__main__":
    main()
