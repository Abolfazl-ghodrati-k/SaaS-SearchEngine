"""One-shot rerun after fixing isolated shadow schema-oracle/teardown defects."""

import json
import subprocess
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import AUDIT, PILOT, ROOT, SMOKE, TEST


def main():
    output = ROOT / "docs/architecture/kafka-search-migration/evidence/T04/runtime2"
    output.mkdir(parents=True, exist_ok=False)
    report = {"started_utc": datetime.now(timezone.utc).isoformat(), "status": "starting"}

    def save():
        (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(command, name, timeout=600):
        with (output / name).open("x") as f:
            subprocess.run(
                command, cwd=ROOT, check=True, stdout=f, stderr=subprocess.STDOUT, timeout=timeout
            )

    save()
    try:
        run(["docker", "pause", AUDIT], "audit-pause.log")
        run(PILOT + ["stop", "kafka"], "pilot-stop.log")
        run(SMOKE + ["up", "-d", "--wait", "--wait-timeout", "300", "kafka"], "smoke-start.log")
        run(
            TEST
            + ["up", "-d", "--wait", "--wait-timeout", "300", "test-postgres", "test-opensearch"],
            "test-start.log",
        )
        report["image_id"] = subprocess.check_output(
            ["docker", "image", "inspect", "search-platform-dev:local", "--format", "{{.Id}}"],
            text=True,
        ).strip()
        for script in (
            "cleanup_failed_shadow_probe",
            "convergence_probe",
            "shadow_probe",
            "consumer_crash_probe",
        ):
            report["status"] = script + "_running"
            save()
            run(
                TEST
                + [
                    "run",
                    "--rm",
                    "--no-deps",
                    "-e",
                    "KAFKA_BOOTSTRAP_SERVERS=kafka:9092",
                    "-v",
                    str(ROOT / "qualification") + ":/qualification:ro",
                    "tests",
                    "python",
                    "/qualification/kafka/" + script + ".py",
                ],
                script + ".log",
            )
        report.update(status="passed", normal_cutover=False, application_writers_started=False)
    except Exception as exc:
        report.update(status="failed", reason=str(exc), error_type=type(exc).__name__)
        raise
    finally:
        save()
        try:
            run(TEST + ["stop", "test-postgres", "test-opensearch"], "test-stop.log")
            run(SMOKE + ["stop", "kafka"], "smoke-stop.log")
            run(
                PILOT + ["up", "-d", "--wait", "--wait-timeout", "300", "kafka"], "pilot-resume.log"
            )
        except Exception as exc:
            report["environment_restore_error"] = type(exc).__name__
        state = subprocess.run(
            ["docker", "inspect", AUDIT, "--format", "{{.State.Running}} {{.State.Paused}}"],
            capture_output=True,
            text=True,
        )
        if state.returncode == 0 and state.stdout.strip() == "true true":
            run(["docker", "unpause", AUDIT], "audit-resume.log")
            report["audit_resumed"] = True
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
