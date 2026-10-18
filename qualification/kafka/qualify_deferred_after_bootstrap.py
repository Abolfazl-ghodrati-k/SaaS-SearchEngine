"""One-shot T09-C qualification after the frozen 0079 bootstrap; writers stay off."""

import hashlib
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/T09"
PATCH = EVIDENCE / "deferred-generation.patch"
BOOTSTRAP = ROOT / "docs/architecture/kafka-search-migration/evidence/T12/after-suite3.json"
PRIVATE = Path.home() / ".cache/search-platform-pilot/20261009-pilot/pilot.env"
PILOT = [
    "docker",
    "compose",
    "--project-name",
    "search-pilot-20261009-pilot",
    "--env-file",
    str(PRIVATE),
]
for filename in (
    "compose.yaml",
    "compose.kafka.yaml",
    "compose.kafka-workers.yaml",
    "compose.kafka-qualification.yaml",
):
    PILOT += ["-f", filename]
SMOKE = ["docker", "compose", "--project-name", "search-kafka-smoke", "-f", "compose.kafka.yaml"]
TEST = [
    "docker",
    "compose",
    "--project-name",
    "search-kafka-migration",
    "--env-file",
    ".env.example",
    "--profile",
    "test",
]
AUDIT = "search-pilot-20261009-pilot-probe-run-6d684e7baded"


def run(arguments, filename, timeout=1200):
    with (EVIDENCE / filename).open("x") as output:
        subprocess.run(
            arguments,
            cwd=ROOT,
            check=True,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )


def main():
    report_path = EVIDENCE / "deferred-qualification.json"
    if report_path.exists():
        raise ValueError("Preserve prior qualification evidence")
    expected_patch = hashlib.sha256(PATCH.read_bytes()).hexdigest()
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "status": "waiting_for_0079_bootstrap",
        "patch_sha256": expected_patch,
    }
    paused, broker_changed, source_applied = False, False, False

    def save():
        report_path.write_text(json.dumps(report, indent=2) + "\n")

    save()
    try:
        deadline = time.monotonic() + 10800
        while time.monotonic() < deadline:
            prior = json.loads(BOOTSTRAP.read_text()) if BOOTSTRAP.exists() else {}
            if prior.get("status") == "failed":
                raise ValueError("0079 bootstrap prerequisite failed")
            if prior.get("status") == "ready_for_shadow_workflow":
                break
            time.sleep(10)
        else:
            raise TimeoutError("0079 bootstrap did not complete")
        if hashlib.sha256(PATCH.read_bytes()).hexdigest() != expected_patch:
            raise ValueError("Prepared patch changed after review")
        frozen = json.loads(
            (
                ROOT
                / "docs/architecture/kafka-search-migration/evidence/T16/software-freeze79-manifest.json"
            ).read_text()
        )
        for name, expected in frozen["files"].items():
            if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected:
                raise ValueError("Frozen source changed before applying patch: " + name)
        state = subprocess.run(
            ["docker", "inspect", AUDIT, "--format", "{{.State.Running}} {{.State.Paused}}"],
            capture_output=True,
            text=True,
        )
        if state.returncode == 0 and state.stdout.strip() == "true false":
            run(["docker", "pause", AUDIT], "audit-pause80.log")
            paused = True
        # SQL fixture events must never enter the retained pilot's real topic.
        # Reuse the isolated smoke broker for all optional broker tests instead.
        run(PILOT + ["stop", "kafka"], "pilot-broker-pause80.log")
        broker_changed = True
        run(
            SMOKE + ["up", "-d", "--wait", "--wait-timeout", "300", "kafka"],
            "test-broker-start80.log",
        )
        network = json.loads(
            subprocess.check_output(["docker", "inspect", "search-kafka-smoke-kafka-1"], text=True)
        )[0]["NetworkSettings"]["Networks"]
        if "search-kafka-migration_default" not in network:
            run(
                [
                    "docker",
                    "network",
                    "connect",
                    "--alias",
                    "kafka",
                    "search-kafka-migration_default",
                    "search-kafka-smoke-kafka-1",
                ],
                "test-broker-network80.log",
            )
        run(["git", "apply", "--check", str(PATCH)], "patch-check80.log")
        run(["git", "apply", str(PATCH)], "patch-apply80.log")
        source_applied = True
        report["status"] = "source_patch_applied"
        save()
        run(
            [str(ROOT / ".venv/bin/ruff"), "format", "--check", "src", "tests", "migrations"],
            "format80.log",
        )
        run([str(ROOT / ".venv/bin/ruff"), "check", "src", "tests", "migrations"], "lint80.log")
        run([str(ROOT / ".venv/bin/mypy")], "mypy80.log")
        run(["docker", "compose", "--env-file", ".env.example", "build", "api"], "build80.log")
        modules = [
            "tests/test_kafka_generation_deferral.py",
            "tests/test_kafka_infrastructure.py",
            "tests/test_kafka_transport.py",
            "tests/test_kafka_integration.py",
            "tests/test_indexed_search.py",
            "tests/test_indexed_grouping.py",
            "tests/test_indexed_expiry.py",
            "tests/test_kafka_operations.py",
            "tests/test_reverse_reconciliation.py",
            "tests/test_rich_migration_history.py",
            "tests/test_reconciliation_failure_migration.py",
            "tests/test_generation_rollback.py",
            "tests/test_plan_generation_activation.py",
            "tests/test_catalog_assembly_evidence.py",
        ]
        report["status"] = "focused_tests_running"
        save()
        run(
            TEST
            + [
                "run",
                "--rm",
                "-e",
                "KAFKA_TEST_ENABLED=1",
                "-e",
                "KAFKA_BOOTSTRAP_SERVERS=kafka:9092",
                "tests",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
            ]
            + modules,
            "focused80.log",
            timeout=1800,
        )
        report["status"] = "focused_tests_passed"
        save()
        run(PILOT + ["run", "--rm", "--no-deps", "migrate"], "retained-upgrade80.log")
        run(
            PILOT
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
                "SELECT version_num FROM alembic_version",
            ],
            "retained-head80.txt",
        )
        if (EVIDENCE / "retained-head80.txt").read_text().strip() != "0080":
            raise ValueError("Retained schema did not reach 0080")
        report.update(
            status="focused_0080_qualified",
            source_applied=True,
            schema_revision="0080",
            application_writers_started=False,
            normal_cutover=False,
            full_0080_regression="required_after_remaining_engineering",
        )
        save()
    except Exception as exc:
        report.update(
            status="failed",
            source_applied=source_applied,
            error_type=type(exc).__name__,
            reason=str(exc),
        )
        save()
        raise
    finally:
        # Finish unaffected read-only audit work even if the candidate test fails.
        if broker_changed:
            try:
                run(TEST + ["stop", "test-postgres", "test-opensearch"], "test-services-stop80.log")
                run(SMOKE + ["stop", "kafka"], "test-broker-stop80.log")
                run(
                    PILOT + ["up", "-d", "--wait", "--wait-timeout", "300", "kafka"],
                    "pilot-broker-resume80.log",
                )
            except Exception as exc:
                report["environment_restore_error"] = type(exc).__name__
        if paused:
            try:
                run(["docker", "unpause", AUDIT], "audit-resume80.log")
                report["read_only_audit_resumed"] = True
            except Exception as exc:
                report["audit_resume_error"] = type(exc).__name__
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
