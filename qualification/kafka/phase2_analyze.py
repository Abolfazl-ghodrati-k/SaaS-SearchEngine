"""Analyze Phase 2 evidence with unchanged Phase 1 interval/statistical definitions."""

import json
from pathlib import Path

from qualification.kafka.phase1_analyze import analyze


def main():
    evidence = (
        Path(__file__).resolve().parents[2]
        / "docs/architecture/kafka-search-migration/evidence/phase-2"
    )
    result = {}
    for path in sorted(evidence.iterdir()):
        if not path.is_dir() or not (path / "result.json").exists():
            continue
        run = analyze(path)
        report = json.loads((path / "result.json").read_text())
        if report.get("aggregate_diagnostics") is False and "summary" in run:
            run["occupancy"] = {
                "method": "not captured: aggregate diagnostics disabled for production-default overhead comparison"
            }
            run["aggregate_phase_correlations"]["mode"] = (
                "disabled intentionally; capture only threshold events when slow mode is enabled"
            )
            run["http_correlations"]["mode"] = (
                "full timelines and aggregate phases intentionally disabled"
            )
        result[path.name] = run
    (evidence / "analysis.json").write_text(json.dumps(result, indent=2) + "\n")
    for name, run in result.items():
        summary = run.get("summary", {})
        if summary:
            print(
                name,
                summary["attempted"],
                summary["successful"],
                *(round(summary["operation_" + p + "_ms"], 1) for p in ("p50", "p95", "p99")),
            )
        else:
            print(name, run.get("status"), run.get("error"))


if __name__ == "__main__":
    main()
