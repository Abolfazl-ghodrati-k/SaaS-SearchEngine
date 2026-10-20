"""Finalize local ledgers/report only after successful regression and preservation audit."""

import json
import re
import subprocess
import sys
import time

from qualification.kafka.phase35_final import EVIDENCE
from qualification.kafka.qualify_deferred_after_bootstrap import ROOT


def main():
    result = EVIDENCE / "isolated-full-suite-result.json"
    after = EVIDENCE / "after-isolated-regression-inventory.json"
    deadline = time.monotonic() + 10800
    while not result.exists() or not after.exists():
        if result.exists() and json.loads(result.read_text())["exit"]:
            raise RuntimeError("Full suite failed; no engineering completion is recorded")
        if time.monotonic() > deadline:
            raise TimeoutError("Regression has not finished")
        time.sleep(10)
    assert json.loads(result.read_text())["exit"] == 0
    subprocess.run(
        [sys.executable, "-m", "qualification.kafka.phase35_verify"], cwd=ROOT, check=True
    )
    subprocess.run(
        [sys.executable, "-m", "qualification.kafka.phase35_report"], cwd=ROOT, check=True
    )
    summary = next(
        line.strip()
        for line in reversed((EVIDENCE / "isolated-full-suite.log").read_text().splitlines())
        if re.search(r"\d+ passed", line)
    )
    ledger = ROOT / "docs/architecture/kafka-search-migration/TASKS.md"
    text = ledger.read_text()
    for task in ("3.5.9", "3.5.10"):
        text = text.replace(f"|{task}|IN_PROGRESS|", f"|{task}|COMPLETE|")
    text = text.replace(
        "Focused88PASS; Ruff/format/strictmypy142PASS; full regression follow-up running",
        f"Focused88PASS; Ruff/format/strictmypy142PASS; fresh full suite: {summary}",
    )
    text = text.replace(
        "|Full suite required before engineering completion|Finish explicit bytecode-prepared unchanged full suite; audit cleanup|",
        "|Original tighter-runner full-suite failure preserved|Completed bytecode-prepared full suite and cleanup audit; no weakened assertions|",
    )
    text = text.replace(
        "|Final report generator prepared; engineering completion pending|Final regression and preservation gate|Generate report only after successful full suite and audit, then stop|",
        "|Report A–Q and preservation audit COMPLETE; engineering COMPLETE, performance FAILED_TESTS|Required latency/cohort gates remain failed|Stop before Phase4A; retain exact reproducible failed baseline|",
    )
    ledger.write_text(text)
    checkpoint = f"""\nP3.5 final checkpoint: ENGINEERING COMPLETE; original PERFORMANCE QUALIFICATION FAILED_TESTS. Fresh immutable31379c6 full regression: {summary}; exact command/result in evidence/phase-3.5/isolated-full-suite-result.json. Existing isolated full-suite test roles with test-runner2CPU/1536MiB and temporary bytecode preparation; APIbenchmarks stay2workers×pool3, overflow0,1.5CPU/768MiB. Earlier full runs each1FAILED/1336PASS/3SKIP remain preserved; the second also had2cleanup errors, then only its two recorded test UUIDs were removed and original retained inventory restored exactly. No assertions/deadlines weakened. Focused88PASS, migration round-trip2PASS, Ruff/format/strictmypy142PASS. All31timed workloads24437/24437correct. Ordinary bounded-facet pagination8→6OpenSearch requests; continuation aggregation2→0; oversized extra traced allocation9160444→322bytes. Finalnative120s candidate p95/p99486.2/818.9 and532.7/827.6ms; original400/800/cohortgatesFAIL. Aggregate-lightp95 and nativepaginationp99 regressions are explicit. Remaining WALsync/host-quota/first-page costs require bounded subsequent investigation, not weakened durability. Final report performance/PHASE-3.5-STABILIZATION.md and final-verification.json complete; inherited unrelatedbytes, catalog/head/work inventories, forcedRLS/privileges preserved; zeroowned sessions/leases/openclienttransactions, only originalhealthy3servicesrunning. Phase4A notstarted; stop.\n"""
    with ledger.open("a") as output:
        output.write(checkpoint)
    with (ledger.parent / "PROGRESS.md").open("a") as output:
        output.write(checkpoint)
    subprocess.run(
        [sys.executable, "-m", "qualification.kafka.phase35_verify"], cwd=ROOT, check=True
    )
    print("COMPLETE: " + summary, flush=True)


if __name__ == "__main__":
    main()
