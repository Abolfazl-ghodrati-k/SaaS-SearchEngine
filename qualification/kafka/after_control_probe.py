"""One-shot driver comparison and unchanged workload after control tests pass."""

import json
import os
import subprocess
import time

from qualification.kafka.instrumented_probe import main as instrumented
from qualification.kafka.qualify_deferred_after_bootstrap import AUDIT, PILOT, ROOT


def main():
    control = ROOT / "docs/architecture/kafka-search-migration/evidence/T06/control1/result.json"
    output = ROOT / "docs/architecture/kafka-search-migration/evidence/T14/after-control1.json"
    if output.exists():
        raise ValueError("Preserve existing follow-up evidence")
    report = {"status": "waiting_for_control_gate"}

    def save():
        output.write_text(json.dumps(report, indent=2) + "\n")

    save()
    try:
        deadline = time.monotonic() + 3600
        while time.monotonic() < deadline:
            result = json.loads(control.read_text())
            if result.get("finished_utc"):
                if result["status"] != "passed" or result.get("environment_restore_error"):
                    raise ValueError("Fix control qualification before another measurement")
                break
            time.sleep(5)
        else:
            raise TimeoutError("Control qualification completion not observed")
        actual = subprocess.check_output(
            ["docker", "image", "inspect", "search-platform-dev:local", "--format", "{{.Id}}"],
            text=True,
        ).strip()
        if actual != result["image_id"]:
            raise ValueError("Qualified image changed")
        report.update(status="driver_comparison", image_id=actual)
        save()
        subprocess.run(["docker", "pause", AUDIT], check=True, capture_output=True)
        try:
            for mode in ("default", "deadline"):
                logfile = (
                    ROOT
                    / f"docs/architecture/kafka-search-migration/evidence/T14/commit-probe2-{mode}.log"
                )
                command = PILOT + [
                    "-f",
                    str(ROOT / "qualification/kafka/.runtime/load-driver.yaml"),
                    "--profile",
                    "test",
                    "run",
                    "--rm",
                    "--no-deps",
                    "--user",
                    f"{os.getuid()}:{os.getgid()}",
                    "-v",
                    str(ROOT / "qualification") + ":/qualification:ro",
                    "-e",
                    "COMMIT_DRIVER=" + mode,
                    "probe",
                    "python",
                    "/qualification/kafka/commit_probe.py",
                ]
                with logfile.open("x") as f:
                    subprocess.run(
                        command,
                        cwd=ROOT,
                        check=True,
                        stdout=f,
                        stderr=subprocess.STDOUT,
                        timeout=300,
                    )
        finally:
            subprocess.run(["docker", "unpause", AUDIT], check=True, capture_output=True)
        report["status"] = "phase_measurement"
        save()
        instrumented("2")
        report["status"] = "completed"
        save()
    except Exception as exc:
        report.update(status="failed", reason=str(exc), error_type=type(exc).__name__)
        save()
        raise


if __name__ == "__main__":
    main()
