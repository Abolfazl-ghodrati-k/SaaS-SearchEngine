"""Collect mixed traffic through a normal owned rebuild and rollback rehearsal."""

import json
import os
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


def barrier(process, log, marker, timeout):
    deadline = time.monotonic() + timeout
    while marker not in log.read_text():
        if process.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError("Rebuild rehearsal stopped before " + marker)
        time.sleep(0.5)


def main():
    name = os.environ.get("TASK18_REBUILD_RUN", "finish-rebuild-under-traffic")
    assert name.startswith("finish-") and "/" not in name
    controller_log = EVIDENCE / (name + "-controller.log")
    traffic_log = EVIDENCE / (name + "-requests.log")
    finished = EVIDENCE / (name + ".json")
    assert not controller_log.exists() and not finished.exists() and not traffic_log.exists()
    started = time.monotonic()
    with controller_log.open("w") as controller_output, traffic_log.open("w") as traffic_output:
        controller = subprocess.Popen(
            COMPOSE
            + [
                "run",
                "--rm",
                "--no-deps",
                "-e",
                "TASK18_REBUILD_RUN=" + name,
                "-e",
                "TASK18_REBUILD_RESUME=" + os.environ.get("TASK18_REBUILD_RESUME", "false"),
                "--name",
                "task18-rebuild-traffic-controller",
                "-T",
                "tests",
                "python",
                "/app/qualification/task18/rebuild_traffic.py",
            ],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=controller_output,
            stderr=subprocess.STDOUT,
            text=True,
        )
        traffic = None
        try:
            barrier(controller, controller_log, "REBUILD_TRAFFIC_READY", 300)
            argv = [
                "node",
                "qualification/task18/traffic.mjs",
                "--duration",
                "600",
                "--maximum-duration",
                "3600",
                "--rate",
                "50",
                "--allowed-cursor-tenant",
                "1",
                "--until-file",
                str(finished),
                "--output",
                str(EVIDENCE / (name + "-requests")),
            ]
            traffic = subprocess.Popen(
                argv, cwd=ROOT, stdout=traffic_output, stderr=subprocess.STDOUT
            )
            controller.stdin.write("\n")
            controller.stdin.flush()
            barrier(controller, controller_log, "REBUILD_ACTIVE_ROLLBACK_READY", 3300)
            # Keep the new generation serving for a measured 20-second interval.
            time.sleep(20)
            controller.stdin.write("\n")
            controller.stdin.flush()
            controller_exit = controller.wait(timeout=300)
            assert controller_exit == 0, "Preserved controller output contains the failure"
            traffic_exit = traffic.wait(timeout=3600)
            result = dict(
                controller_exit=controller_exit,
                traffic_exit=traffic_exit,
                seconds=time.monotonic() - started,
                traffic_command=argv,
                scope="single local fixed-resource worker/controller and API; canonical result parity and typed cursor faults under real managed transitions",
            )
            (EVIDENCE / (name + "-execution.json")).write_text(json.dumps(result, indent=2))
            print(json.dumps(result), flush=True)
        finally:
            for process in (controller, traffic):
                if process is not None and process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=10)
            subprocess.run(
                ["docker", "stop", "-t", "5", "task18-rebuild-traffic-controller"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            controller.stdin.close()


if __name__ == "__main__":
    main()
