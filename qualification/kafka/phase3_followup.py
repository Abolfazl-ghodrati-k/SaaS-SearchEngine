"""Bounded Phase 3 attribution, quota sensitivity, production smoke and regressions."""

import subprocess
import sys

from qualification.kafka.phase3_analyze import EVIDENCE
from qualification.kafka.qualify_deferred_after_bootstrap import ROOT


def main():
    runs = [
        ("attribution-reference", "5", "30", []),
        ("attribution-selected", "3,3", "30", ["--slow", "--restart-probe"]),
        ("quota-fixed-r1", "3,3", "60", ["--light"]),
        ("quota-2cpu-r1", "3,3", "60", ["--light", "--api-cpus", "2.0"]),
        ("quota-fixed-r2", "3,3", "60", ["--light"]),
        ("quota-2cpu-r2", "3,3", "60", ["--light", "--api-cpus", "2.0"]),
        (
            "production-smoke",
            "3,3",
            "30",
            ["--production", "--cursor-restart-probe", "--light", "--no-aggregate"],
        ),
    ]
    for label, pools, seconds, flags in runs:
        command = [
            sys.executable,
            "-m",
            "qualification.kafka.phase3_campaign",
            "--label",
            label,
            "--pools",
            pools,
            "--seconds",
            seconds,
            "--source-manifest",
            str(EVIDENCE.parent / "phase-2/optimized-source-manifest.json"),
            *flags,
        ]
        print("START " + label, flush=True)
        assert subprocess.run(command, cwd=ROOT).returncode == 0, label
    print("START selected-pool-regression", flush=True)
    assert (
        subprocess.run(
            [sys.executable, "-m", "qualification.kafka.phase3_regression", "--pool", "3"], cwd=ROOT
        ).returncode
        == 0
    )


if __name__ == "__main__":
    main()
