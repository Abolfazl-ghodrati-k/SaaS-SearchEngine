"""One-shot owned-pilot upgrade after the active full regression succeeds.

No recurring scheduling or serving cutover. Every dependency is checked before
the next action; failures preserve evidence and stop the sequence.
"""

import hashlib
import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "search-pilot-20261009-pilot"
PRIVATE = Path.home() / ".cache/search-platform-pilot/20261009-pilot"
AUDIT = PROJECT + "-probe-run-6d684e7baded"
RUNTIME = ROOT / "qualification/kafka/.runtime"
EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/T12"
COMPOSE = ["docker", "compose", "--project-name", PROJECT, "--env-file", str(PRIVATE / "pilot.env")]
for filename in (
    "compose.yaml",
    "compose.kafka.yaml",
    "compose.kafka-workers.yaml",
    "compose.kafka-qualification.yaml",
):
    COMPOSE += ["-f", str(ROOT / filename)]


def run(arguments, logfile, timeout=1200):
    with (EVIDENCE / logfile).open("x") as output:
        subprocess.run(
            arguments,
            cwd=ROOT,
            check=True,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )


def main():
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    report_path = EVIDENCE / "after-suite3.json"
    if report_path.exists():
        raise ValueError("Preserve existing advance evidence")
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "status": "waiting_for_regression",
    }

    def save():
        report_path.write_text(json.dumps(report, indent=2) + "\n")

    save()
    try:
        deadline = time.monotonic() + 7200
        log = Path("/tmp/kafka-migration-full-suite3.log")
        while time.monotonic() < deadline:
            content = log.read_text() if log.exists() else ""
            if re.search(r"^FAILED |^ERROR |\d+ failed,", content, re.MULTILINE):
                raise ValueError("Full regression has a recorded failure")
            result = re.search(
                r"^(\d+) passed, (\d+) skipped, .* in ([0-9.]+)s", content, re.MULTILINE
            )
            if result:
                report["regression"] = {
                    "passed": int(result[1]),
                    "skipped": int(result[2]),
                    "seconds": float(result[3]),
                }
                break
            time.sleep(10)
        else:
            raise TimeoutError("Full regression completion not observed")
        if report["regression"]["passed"] != 1245 or report["regression"]["skipped"] != 3:
            raise ValueError("Unexpected frozen regression identity/count")
        owner = json.loads((PRIVATE / "owner.json").read_text())
        if owner["repository"] != str(ROOT) or owner["project"] != PROJECT:
            raise ValueError("Retained environment ownership mismatch")
        manifest = json.loads(
            (
                ROOT
                / "docs/architecture/kafka-search-migration/evidence/T16/software-freeze79-manifest.json"
            ).read_text()
        )
        for name, expected in manifest["files"].items():
            if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected:
                raise ValueError("Source changed after software freeze: " + name)
        actual_image = subprocess.check_output(
            ["docker", "image", "inspect", "search-platform-dev:local", "--format", "{{.Id}}"],
            text=True,
        ).strip()
        if actual_image != manifest["docker_image_id"]:
            raise ValueError("Qualified image changed")
        backup = json.loads(
            (
                ROOT
                / "docs/architecture/kafka-search-migration/evidence/T13/backup-restore-verified.json"
            ).read_text()
        )
        archive = RUNTIME / "retained-pilot-before77/canonical-before.dump"
        hasher = hashlib.sha256()
        with archive.open("rb") as source:
            for part in iter(lambda: source.read(1048576), b""):
                hasher.update(part)
        if backup["full_restore_exit"] != 0 or hasher.hexdigest() != backup["sha256"]:
            raise ValueError("Fully restored backup no longer matches")
        report["status"] = "software_and_backup_verified"
        save()
        run(
            [
                "docker",
                "compose",
                "--project-name",
                "search-kafka-migration",
                "--env-file",
                ".env.example",
                "--profile",
                "test",
                "stop",
                "test-postgres",
                "test-opensearch",
            ],
            "test-services-stop.log",
        )
        run(COMPOSE + ["run", "--rm", "--no-deps", "migrate"], "retained-upgrade79.log")
        query = "SELECT version_num FROM alembic_version; SELECT tenant_id,lifecycle,count(*) FROM platform.canonical_item WHERE tenant_id IN ('pilot-20261009-pilot-pars','pilot-20261009-pilot-aria','pilot-20261009-pilot-khaneh') GROUP BY tenant_id,lifecycle ORDER BY tenant_id,lifecycle; SELECT origin,count(*) AS retained,count(*) FILTER(WHERE handled_at IS NULL) AS unfinished FROM platform.kafka_event GROUP BY origin ORDER BY origin"
        run(
            COMPOSE
            + [
                "exec",
                "-T",
                "postgres",
                "psql",
                "-U",
                "search_admin",
                "-d",
                "search",
                "-At",
                "-c",
                query,
            ],
            "retained-after79-inventory.txt",
        )
        inventory = (EVIDENCE / "retained-after79-inventory.txt").read_text()
        if not inventory.startswith("0079\n") or inventory.count("|active|50000") != 3:
            raise ValueError("Upgraded schema or retained active counts differ")
        report["status"] = "retained_schema_upgraded"
        save()
        run(["docker", "unpause", AUDIT], "audit-resume.log")
        report["audit_resumed"] = True
        save()
        run(
            [
                "docker",
                "compose",
                "--project-name",
                "search-kafka-smoke",
                "-f",
                "compose.kafka.yaml",
                "stop",
                "kafka",
            ],
            "smoke-broker-stop.log",
        )
        run(
            COMPOSE + ["up", "-d", "--wait", "--wait-timeout", "300", "kafka"],
            "pilot-broker-start.log",
        )
        run(COMPOSE + ["run", "--rm", "kafka-init"], "pilot-topics-init.log")
        report.update(
            status="ready_for_shadow_workflow",
            schema_revision="0079",
            normal_cutover=False,
            application_writers_started=False,
            finished_utc=datetime.now(timezone.utc).isoformat(),
        )
        save()
    except Exception as exc:
        report.update(status="failed", error_type=type(exc).__name__, reason=str(exc))
        save()
        raise


if __name__ == "__main__":
    main()
