"""Fresh focused/security/static gate for the unchanged selected production source."""

import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.7"


def run(command, label):
    started = time.monotonic()
    with (OUT / (label + ".log")).open("x") as log:
        result = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    report = {
        "command": command,
        "exit": result.returncode,
        "elapsed_seconds": time.monotonic() - started,
    }
    (OUT / (label + "-result.json")).write_text(json.dumps(report, indent=2) + "\n")
    assert result.returncode == 0, label


def main():
    prior = OUT.parent / "phase-3.5"
    private = ROOT / "qualification/kafka/.runtime/phase37"
    config = json.loads((prior / "final-focused-configuration.json").read_text())
    override = private / "focused.json"
    override.write_text(json.dumps(config, indent=2) + "\n")
    (OUT / "focused-configuration.json").write_text(json.dumps(config, indent=2) + "\n")
    command = json.loads((prior / "final-focused-tests-result.json").read_text())["command"]
    old = next(v for v in command if v.endswith("/phase35/final-focused.json"))
    command[command.index(old)] = str(override)
    command[command.index("phase35-final-focused")] = "phase37-focused"
    run(command, "focused-tests")
    helpers = [
        str(p.relative_to(ROOT))
        for p in sorted((ROOT / "qualification/kafka").glob("phase37_*.py"))
    ]
    for label, command in [
        ("ruff", [".venv/bin/ruff", "check", "src", "tests", "migrations", *helpers]),
        ("format", [".venv/bin/ruff", "format", "--check", "src", "tests", "migrations", *helpers]),
        ("mypy", [".venv/bin/mypy", "--strict", "src"]),
        ("migration-heads", [".venv/bin/alembic", "heads"]),
    ]:
        run(command, label)


if __name__ == "__main__":
    main()
