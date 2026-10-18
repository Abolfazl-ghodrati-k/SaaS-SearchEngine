"""Fresh full S3 baseline after timing; never reuses the incomplete prior ledger."""

import hashlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT


def main():
    evidence = ROOT / "docs/architecture/kafka-search-migration/evidence/T13"
    report_path = evidence / "s3-restart1-supervisor.json"
    if report_path.exists():
        raise ValueError("Preserve prior audit supervisor evidence")
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "status": "waiting_for_timing",
        "scope": "Fresh post-upgrade pre-renewal canonical/engine baseline; full S3 qualification still requires renewal, Kafka, search/failure gates",
    }

    def save():
        report_path.write_text(json.dumps(report, indent=2) + "\n")

    save()
    try:
        deadline = time.monotonic() + 1800
        prerequisite = (
            ROOT / "docs/architecture/kafka-search-migration/evidence/T14/s1-pair2/result.json"
        )
        while time.monotonic() < deadline:
            state = json.loads(prerequisite.read_text())
            if state.get("finished_utc"):
                if state.get("api_stop_error"):
                    raise ValueError("Stop experimental API before audit")
                break
            time.sleep(5)
        else:
            raise TimeoutError("Timing stage not complete")
        services = subprocess.check_output(
            [
                "docker",
                "ps",
                "--filter",
                "label=com.docker.compose.project=search-pilot-20261009-pilot",
                "--format",
                '{{.Label "com.docker.compose.service"}}',
            ],
            text=True,
        ).splitlines()
        writers = {
            "api",
            "worker",
            "kafka-consumer",
            "indexer",
            "reconciler",
            "snapshot-applier",
            "ingestion-worker",
            "generations",
        }
        if writers.intersection(services):
            raise ValueError("Stop application writers before baseline")
        report.update(
            status="full_read_only_audit_running",
            container="kafka-s3-canonical-audit-oct18",
            helper_sha256=hashlib.sha256(
                (ROOT / "qualification/kafka/convergence.py").read_bytes()
            ).hexdigest(),
        )
        save()
        registry = ROOT / "qualification/kafka/.runtime/current-audit.json"
        registry.write_text(
            json.dumps(
                {
                    "container": report["container"],
                    "output": "audits/s3-oct18-restart1",
                    "writers_stopped": True,
                },
                indent=2,
            )
            + "\n"
        )
        command = PILOT + [
            "-f",
            str(ROOT / "qualification/kafka/.runtime/audit-driver.yaml"),
            "--profile",
            "test",
            "run",
            "--rm",
            "--no-deps",
            "--name",
            report["container"],
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "-v",
            str(ROOT) + ":/workspace:ro",
            "-v",
            str(ROOT / "qualification") + ":/qualification",
            "probe",
            "python",
            "/qualification/kafka/convergence.py",
            "--state",
            "/workspace/docs/p1/pilot-evidence/20261009-pilot/remediation/state.json",
            "--output",
            "/qualification/kafka/.runtime/audits/s3-oct18-restart1",
            "--count",
            "50000",
            "--writers-stopped",
        ]
        with (evidence / "convergence-s3-oct18-restart1.log").open("x") as f:
            result = subprocess.run(
                command, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, timeout=21600
            )
        report["exit"] = result.returncode
        data_path = ROOT / "qualification/kafka/.runtime/audits/s3-oct18-restart1/result.json"
        if data_path.exists():
            result_data = json.loads(data_path.read_text())
            shutil.copyfile(data_path, evidence / "convergence-s3-oct18-restart1.json")
            report["baseline_converged"] = result_data.get("qualified", False)
        report["status"] = (
            "baseline_converged"
            if report.get("baseline_converged") and result.returncode == 0
            else "baseline_incomplete_or_drift"
        )
    except Exception as exc:
        report.update(status="failed", reason=str(exc), error_type=type(exc).__name__)
        raise
    finally:
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
