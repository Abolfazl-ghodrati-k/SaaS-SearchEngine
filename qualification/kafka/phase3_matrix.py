"""Interleave equivalent fixed-resource optimized-image comparisons, fail closed."""

import json
import subprocess
import sys
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import ROOT

EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3"


def main():
    order = [
        ("A", "4"),
        ("B", "2,2"),
        ("C", "6"),
        ("D", "3,3"),
        ("D", "3,3"),
        ("C", "6"),
        ("B", "2,2"),
        ("A", "4"),
    ]
    runs = []
    counts = {}
    for config, pools in order:
        counts[config] = counts.get(config, 0) + 1
        label = f"matrix-{config.lower()}-r{counts[config]}"
        command = [
            sys.executable,
            "-m",
            "qualification.kafka.phase3_campaign",
            "--label",
            label,
            "--pools",
            pools,
            "--seconds",
            "120",
            "--light",
            "--source-manifest",
            str(EVIDENCE.parent / "phase-2/optimized-source-manifest.json"),
        ]
        runs.append({"label": label, "command": command})
    plan = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "runs": runs,
        "rationale": "A/B compare processes at budget4; C/D at budget6. Reversed second block reduces monotonic host drift; not randomization. Same 120s historical mix, aggregate-only instrumentation, slow capture disabled.",
    }
    (EVIDENCE / "matrix-plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    for run in runs:
        print("START " + run["label"], flush=True)
        result = subprocess.run(run["command"], cwd=ROOT)
        assert result.returncode == 0, run


if __name__ == "__main__":
    main()
