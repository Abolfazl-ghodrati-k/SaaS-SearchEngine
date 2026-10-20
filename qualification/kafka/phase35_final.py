"""Validate the allocation-bounded final candidate; preserve preliminary evidence."""

import difflib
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
    image = subprocess.check_output(
        [
            "docker",
            "image",
            "inspect",
            "search-platform-phase35:bounded-facets",
            "--format",
            "{{.Id}}",
        ],
        text=True,
    ).strip()
    original = ROOT / "qualification/kafka/.runtime/phase35/test-override.json"
    config = json.loads(original.read_text())
    config["services"]["probe"]["image"] = image
    config["services"]["probe"]["environment"]["DATABASE_POOL_SIZE"] = "3"
    focused = original.with_name("final-focused.json")
    focused.write_text(json.dumps(config))
    (EVIDENCE / "final-focused-configuration.json").write_text(json.dumps(config, indent=2) + "\n")
    command = json.loads((EVIDENCE / "focused-tests-result.json").read_text())["command"]
    command[command.index(str(original))] = str(focused)
    command[command.index("phase35-focused")] = "phase35-final-focused"
    print("START final-focused", flush=True)
    run(command, "final-focused-tests")
    baseline = (
        (ROOT / "qualification/kafka/.runtime/phase35/baseline-indexed.py")
        .read_text()
        .splitlines(True)
    )
    candidate = (ROOT / "src/search_platform/search/indexed.py").read_text().splitlines(True)
    (EVIDENCE / "final-indexed-source-change.diff").write_text(
        "".join(
            difflib.unified_diff(
                baseline, candidate, fromfile="phase3/indexed.py", tofile="final-phase35/indexed.py"
            )
        )
    )
    for mode in ("detail", "primary", "scale", "restart"):
        print("START final-" + mode, flush=True)
        run(
            [
                sys.executable,
                "-m",
                "qualification.kafka.phase35_run",
                "--mode",
                mode,
                "--prefix",
                "final-",
                "--candidate-image",
                image,
                "--no-tail-followups",
            ],
            "bounded-" + mode + "-controller",
        )
        print("FINISHED final-" + mode, flush=True)
    for module in ("analyze", "attribution", "cost_map", "exchanges", "details"):
        run(
            [sys.executable, "-m", "qualification.kafka.phase35_" + module],
            "bounded-final-" + module,
        )
    config["services"]["probe"]["environment"]["DATABASE_POOL_SIZE"] = "5"
    full = original.with_name("final-full.json")
    full.write_text(json.dumps(config))
    (EVIDENCE / "final-full-suite-configuration.json").write_text(
        json.dumps(config, indent=2) + "\n"
    )
    before = inventory()
    (EVIDENCE / "before-final-full-suite-inventory.json").write_text(
        json.dumps(before, indent=2) + "\n"
    )
    print("START final-full-suite", flush=True)
    run(
        PILOT
        + [
            "-f",
            str(full),
            "--profile",
            "test",
            "run",
            "--rm",
            "--no-deps",
            "--name",
            "phase35-final-full-suite",
            "probe",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
        ],
        "final-full-suite",
    )
    after = inventory()
    (EVIDENCE / "after-final-full-suite-inventory.json").write_text(
        json.dumps(after, indent=2) + "\n"
    )
    assert before == after
    print("FINISHED final-full-suite", flush=True)


if __name__ == "__main__":
    main()
