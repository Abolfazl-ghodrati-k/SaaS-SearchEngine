"""Launch and actually SIGKILL a process after an observed workflow checkpoint."""

import json
import os
import selectors
import signal
import subprocess
import sys
from pathlib import Path


def kill_at(fixture, mode, point, **payload):
    process = subprocess.Popen(
        [sys.executable, str(Path(__file__).with_name("rich_workflow_crash_probe.py"))],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )
    try:
        process.stdin.write(
            json.dumps({"token": fixture["tokens"][0], "mode": mode, "point": point, **payload})
            + "\n"
        )
        process.stdin.flush()
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            assert selector.select(45), "Crash probe did not reach its checkpoint"
        line = process.stdout.readline()
        assert line.strip() == "CHECKPOINT", (
            process.stderr.read() if process.poll() is not None else line
        )
        os.kill(process.pid, signal.SIGKILL)
        assert process.wait(timeout=15) == -signal.SIGKILL
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=15)
        process.stdin.close()
        process.stdout.close()
        process.stderr.close()
