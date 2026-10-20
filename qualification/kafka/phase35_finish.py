"""Sequential focused follow-up, isolated benchmarks, then full regression."""

import json
import subprocess
import sys
import time

from qualification.kafka.phase2_finish_campaign import inventory
from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT

EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.5"


def run(command, name):
    started = time.time()
    with (EVIDENCE / (name + ".log")).open("x") as log:
        result = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    (EVIDENCE / (name + "-result.json")).write_text(
        json.dumps(
            {
                "command": command,
                "exit": result.returncode,
                "elapsed_seconds": time.time() - started,
            },
            indent=2,
        )
        + "\n"
    )
    assert result.returncode == 0, name


def main():
    assert json.loads((EVIDENCE / "focused-tests-result.json").read_text())["exit"] == 0
    override = ROOT / "qualification/kafka/.runtime/phase35/test-override.json"
    common = PILOT + ["-f", str(override), "--profile", "test", "run", "--rm", "--no-deps"]
    run(
        common
        + [
            "--name",
            "phase35-extra",
            "probe",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/test_phase35_facets.py",
        ],
        "snapshot-final-tests",
    )
    for mode in ("detail", "primary", "scale", "restart"):
        print("START " + mode, flush=True)
        run(
            [sys.executable, "-m", "qualification.kafka.phase35_run", "--mode", mode],
            mode + "-controller",
        )
        print("FINISHED " + mode, flush=True)
    for module in ("analyze", "attribution", "cost_map"):
        run([sys.executable, "-m", "qualification.kafka.phase35_" + module], "final-" + module)
    before = inventory()
    (EVIDENCE / "before-full-suite-inventory.json").write_text(json.dumps(before, indent=2) + "\n")
    print("START full-suite", flush=True)
    run(
        common
        + ["--name", "phase35-full-suite", "probe", "pytest", "-q", "-p", "no:cacheprovider"],
        "full-suite",
    )
    after = inventory()
    (EVIDENCE / "after-full-suite-inventory.json").write_text(json.dumps(after, indent=2) + "\n")
    assert before == after
    print("FINISHED full-suite", flush=True)


if __name__ == "__main__":
    main()
