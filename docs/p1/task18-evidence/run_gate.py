"""Capture exact command, full output and outcome without masking failure."""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

name = sys.argv[1]
command = [
    "docker",
    "compose",
    "--env-file",
    ".env.example",
    "--profile",
    "test",
    "run",
    "--rm",
    "tests",
    *sys.argv[2:],
]
root = Path(__file__).parent
started = time.monotonic()
with (root / f"{name}.log").open("w") as output:
    result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT)
log = (root / f"{name}.log").read_text()
summary = next(
    (
        line
        for line in reversed(log.splitlines())
        if re.search(r"\d+ (passed|failed|errors?)", line)
    ),
    "",
)
counts = {key: 0 for key in ("passed", "failed", "skipped", "errors", "warnings")}
for count, category in re.findall(r"(\d+) (passed|failed|skipped|errors?|warnings?)", summary):
    key = {"error": "errors", "warning": "warnings"}.get(category, category)
    counts[key] = int(count)
runtime = re.search(r"in ([\d.]+)s", summary)
record = {
    "command": command,
    "exit_code": result.returncode,
    "command_runtime_seconds": round(time.monotonic() - started, 3),
    "pytest_summary": summary,
    "pytest_runtime_seconds": float(runtime.group(1)) if runtime else None,
    "pytest_completed": runtime is not None,
    **counts,
}
(root / f"{name}.json").write_text(json.dumps(record, indent=2) + "\n")
print(json.dumps(record, indent=2))
sys.exit(result.returncode)
