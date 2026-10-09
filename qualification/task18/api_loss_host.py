"""Host barriers for one owned Docker API loss and restoration rehearsal."""

import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/p1/task18-evidence"
COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    ".env.example",
    "-f",
    "compose.yaml",
    "-f",
    "qualification/task18/measurements.compose.yaml",
    "--profile",
    "test",
]


def barrier(process, log, marker, timeout=300):
    deadline = time.monotonic() + timeout
    while marker not in log.read_text():
        if process.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError("API-loss rehearsal stopped before " + marker)
        time.sleep(0.5)


def main():
    path = EVIDENCE / "finish-api-instance-loss-controller.log"
    assert not path.exists()
    started = time.monotonic()
    with path.open("w") as output:
        process = subprocess.Popen(
            COMPOSE
            + [
                "run",
                "--rm",
                "--no-deps",
                "--name",
                "task18-api-loss-controller",
                "-T",
                "tests",
                "python",
                "/app/qualification/task18/api_loss.py",
            ],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=output,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            barrier(process, path, "API_REPLICA_LOSS_READY")
            subprocess.run(
                ["docker", "stop", "-t", "0", "search-platform-qualification-api-1"],
                stdout=output,
                stderr=subprocess.STDOUT,
                check=True,
            )
            process.stdin.write("\n")
            process.stdin.flush()
            barrier(process, path, "API_REDUNDANCY_RESTORE_READY")
            subprocess.run(
                ["docker", "start", "search-platform-qualification-api-1"],
                stdout=output,
                stderr=subprocess.STDOUT,
                check=True,
            )
            deadline = time.monotonic() + 180
            while True:
                probe = subprocess.run(
                    [
                        "docker",
                        "exec",
                        "search-platform-qualification-gateway-1",
                        "python",
                        "-c",
                        "import httpx; r=httpx.get('http://search-platform-qualification-api-1:8000/health/ready',timeout=5,trust_env=False); assert r.status_code==200",
                    ],
                    capture_output=True,
                )
                if probe.returncode == 0:
                    break
                if time.monotonic() > deadline:
                    raise TimeoutError("Restored API readiness")
                time.sleep(1)
            process.stdin.write("\n")
            process.stdin.flush()
            result = process.wait(timeout=300)
            assert result == 0, "See preserved controller log"
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=30)
            subprocess.run(
                ["docker", "stop", "-t", "5", "task18-api-loss-controller"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            process.stdin.close()
    record = dict(
        command=COMPOSE
        + [
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "tests",
            "python",
            "/app/qualification/task18/api_loss.py",
        ],
        owned_fault="docker stop -t 0 search-platform-qualification-api-1",
        restore="docker start search-platform-qualification-api-1; successful ready probe",
        exit_code=result,
        seconds=time.monotonic() - started,
    )
    (EVIDENCE / "finish-api-instance-loss-execution.json").write_text(json.dumps(record, indent=2))
    print(json.dumps(record), flush=True)


if __name__ == "__main__":
    main()
