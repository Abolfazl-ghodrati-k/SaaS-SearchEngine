"""Final selected-source measurements; no candidate retained after boundary probe."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.7"
IMAGE = "sha256:31379c6fb3a737fbeab656db708bc1361ed0812d678c3e68083f1043b28dca0e"


def run(command, filename):
    with (OUT / filename).open("x") as log:
        code = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT).returncode
    assert code == 0, (filename, code)


def main():
    baseline = json.loads((OUT / "starting-baseline.json").read_text())
    assert all(v["passed"] for v in baseline["coverage"].values())
    plan = [
        ("native-n5000-u15", 5000, 15, 120),
        ("native-n500-u1", 500, 1, 60),
        ("native-n500-u5", 500, 5, 60),
        ("native-n500-u15", 500, 15, 60),
        ("wal-detail-n5000-u1", 5000, 1, 30),
    ]
    (OUT / "campaign-plan.json").write_text(
        json.dumps(
            {
                "selected_image": IMAGE,
                "runs": plan,
                "decision": "Unconditional fusion rejected during targeted safety probe; no production candidate or redundant paired campaign.",
                "new_optimization_campaign": False,
            },
            indent=2,
        )
        + "\n"
    )
    for label, count, users, seconds in plan:
        print("START", label, flush=True)
        run(
            [sys.executable, str(OUT / "collect.py"), "before-" + label],
            label + "-before-controller.log",
        )
        command = [
            sys.executable,
            str(OUT / "reproduce.py"),
            "--label",
            label,
            "--image",
            IMAGE,
            "--source-manifest",
            str(OUT / "source-manifest.json"),
            "--schema",
            "0083",
            "--pools",
            "3,3",
            "--count",
            str(count),
            "--users",
            str(users),
            "--seconds",
            str(seconds),
        ]
        command += ["--slow"] if label.startswith("wal-") else ["--production", "--no-aggregate"]
        run(command, label + "-controller.log")
        run(
            [sys.executable, str(OUT / "collect.py"), "after-" + label],
            label + "-after-controller.log",
        )
        print("FINISHED", label, flush=True)


if __name__ == "__main__":
    main()
