"""Save an exact argv, complete output, status and measured command duration."""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parents[2]
evidence = root / "docs/p1/task18-evidence"
name, *command = sys.argv[1:]
if not name.startswith("finish-") or "/" in name or not command:
    raise ValueError("Expected a finish-* evidence name and exact command argv")
path = evidence / (name + ".log")
if path.exists():
    raise FileExistsError("Existing execution evidence must be preserved")
began = time.monotonic()
with path.open("w") as output:
    result = subprocess.run(command, cwd=root, stdout=output, stderr=subprocess.STDOUT)
record = dict(
    command=command, exit_code=result.returncode, command_runtime_seconds=time.monotonic() - began
)
log = path.read_text()
summary = next(
    (
        line
        for line in reversed(log.splitlines())
        if re.search(r"\d+ (passed|failed|errors?)", line) and re.search(r"in [\d.]+s", line)
    ),
    "",
)
if summary:
    record.update(
        pytest_summary=summary,
        **{key: 0 for key in ("passed", "failed", "skipped", "errors", "warnings")},
    )
    for count, kind in re.findall(r"(\d+) (passed|failed|skipped|errors?|warnings?)", summary):
        record[dict(error="errors", warning="warnings").get(kind, kind)] = int(count)
    seconds = re.search(r"in ([\d.]+)s", summary)
    record["pytest_runtime_seconds"] = float(seconds[1]) if seconds else None
    record["pytest_completed"] = seconds is not None
record_path = evidence / (name + ".json")
if record_path.exists():
    record_path = evidence / (name + "-execution.json")
if record_path.exists():
    raise FileExistsError("Existing result evidence must be preserved")
record_path.write_text(json.dumps(record, indent=2) + "\n")
print(json.dumps(record), flush=True)
sys.exit(result.returncode)
