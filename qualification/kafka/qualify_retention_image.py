"""Qualify the proven retention image; stage retained upgrade for explicit approval."""

import hashlib
import json
import shutil
import subprocess
import time
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT, TEST


def main():
    out = ROOT / "docs/architecture/kafka-search-migration/evidence/T03/image81"
    out.mkdir(parents=True, exist_ok=False)
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "status": "waiting_for_real_broker_gate",
        "normal_cutover": False,
    }

    def save():
        (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(command, filename, timeout=600):
        with (out / filename).open("x") as log:
            subprocess.run(
                command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, check=True
            )

    save()
    try:
        gate_path = (
            ROOT / "docs/architecture/kafka-search-migration/evidence/T03/retention7/result.json"
        )
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            gate = json.loads(gate_path.read_text()) if gate_path.exists() else {}
            if gate.get("finished_utc"):
                if gate.get("status") != "passed" or gate.get("environment_restore_error"):
                    raise ValueError("Fix the real-broker gate before applying retention")
                break
            time.sleep(5)
        else:
            raise TimeoutError("Real-broker gate completion was not observed")
        candidate = ROOT / "qualification/kafka/candidates/transport_retention"
        for name in ("0081_transport_history_retention.py", "test_kafka_retention.py"):
            source = candidate / name
            if hashlib.sha256(source.read_bytes()).hexdigest() != gate["source_sha256"][name]:
                raise ValueError("Qualified candidate source changed")
        database = ROOT / "src/search_platform/infrastructure/database.py"
        original = database.read_text()
        if 'SCHEMA_REVISION = "0080"' not in original:
            raise ValueError("Expected source schema0080")
        for filename, directory in (
            ("0081_transport_history_retention.py", "migrations/versions"),
            ("test_kafka_retention.py", "tests"),
        ):
            target = ROOT / directory / filename
            if target.exists():
                raise ValueError("Preserve existing application source")
            shutil.copyfile(candidate / filename, target)
        database.write_text(
            original.replace('SCHEMA_REVISION = "0080"', 'SCHEMA_REVISION = "0081"')
        )
        operations = ROOT / "src/search_platform/events/operations.py"
        operations.write_text(
            operations.read_text().replace(
                '"scope": "obsolete_visible_index_evidence"',
                '"scope": "completed_transport_evidence_with_source_replay_identity"',
            )
        )
        report.update(status="source_applied", source_applied=True)
        save()
        files = [
            p
            for directory in ("src", "tests", "migrations")
            for p in (ROOT / directory).rglob("*.py")
        ]
        (out / "source-manifest.json").write_text(
            json.dumps(
                {
                    str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in sorted(files)
                },
                indent=2,
            )
            + "\n"
        )
        run(
            [
                str(ROOT / ".venv/bin/ruff"),
                "format",
                "--check",
                "src",
                "tests",
                "migrations",
                "qualification/kafka",
            ],
            "format.log",
        )
        run(
            [
                str(ROOT / ".venv/bin/ruff"),
                "check",
                "src",
                "tests",
                "migrations",
                "qualification/kafka",
            ],
            "lint.log",
        )
        run([str(ROOT / ".venv/bin/mypy")], "mypy.log")
        run(["docker", "compose", "--env-file", ".env.example", "build", "api"], "build.log", 1200)
        report["image_id"] = subprocess.check_output(
            ["docker", "image", "inspect", "search-platform-dev:local", "--format", "{{.Id}}"],
            text=True,
        ).strip()
        run(
            TEST
            + ["up", "-d", "--wait", "--wait-timeout", "300", "test-postgres", "test-opensearch"],
            "test-start.log",
        )
        run(TEST + ["run", "--rm", "--no-deps", "test-migrate"], "test-migrate.log")
        report["status"] = "testing_built_image"
        save()
        modules = [
            "test_kafka_retention",
            "test_outbox_identity_migration",
            "test_json_database_decoder",
            "test_indexed_budget_transactions",
            "test_kafka_integration",
            "test_kafka_generation_deferral",
            "test_rich_migration_history",
        ]
        run(
            TEST
            + ["run", "--rm", "--no-deps", "tests", "pytest", "-q", "-p", "no:cacheprovider"]
            + ["tests/" + name + ".py" for name in modules],
            "focused.log",
            1800,
        )
        running = subprocess.check_output(
            ["docker", "ps", "--format", "{{.Names}}"], text=True
        ).splitlines()
        allowed = {
            "search-pilot-20261009-pilot-" + name + "-1"
            for name in ("postgres", "opensearch", "kafka")
        }
        if any(
            name.startswith("search-pilot-20261009-pilot-") and name not in allowed
            for name in running
        ):
            raise ValueError("Owned application writers must stay stopped during metadata upgrade")
        query = """SELECT jsonb_build_object('schema',(SELECT version_num FROM alembic_version),
          'canonical',(SELECT jsonb_agg(row_to_json(x) ORDER BY tenant_id) FROM
          (SELECT tenant_id,count(*) FILTER(WHERE lifecycle='active') AS active,
          count(*) FILTER(WHERE lifecycle='tombstoned') AS tombstoned,sum(head_revision) AS head_sum
          FROM platform.canonical_item WHERE tenant_id LIKE 'pilot-20261009-pilot-%' GROUP BY tenant_id) x),
          'outbox_rows',(SELECT count(*) FROM platform.outbox),
          'fanout_rows',(SELECT count(*) FROM platform.catalog_fanout),
          'index_work_rows',(SELECT count(*) FROM platform.index_work),
          'transport_rows',(SELECT count(*) FROM platform.kafka_event))"""
        inspect = PILOT + [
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
        ]
        run(inspect, "retained-before.json")
        before = json.loads((out / "retained-before.json").read_text())
        if (
            before["schema"] != "0080"
            or len(before["canonical"]) != 3
            or any(row["active"] != 50000 for row in before["canonical"])
        ):
            raise ValueError("Retained ownership or canonical baseline changed")
        report.update(
            status="image_0081_qualified_retained_approval_required",
            retained_schema_head="0080",
            retained_database_modified=False,
            application_writers_started=False,
            full_latest_regression="still_required_after_remaining_engineering",
            automatic_retention_scheduling="not_yet_qualified",
            approval_action="Apply schema0081 to the owned retained pilot using the qualified image; preserve original canonical data and verify unchanged inventories",
        )

    except Exception as exc:
        report.update(status="failed", reason=str(exc), error_type=type(exc).__name__)
        raise
    finally:
        try:
            run(TEST + ["stop", "test-postgres", "test-opensearch"], "test-stop.log")
        except Exception as exc:
            report["environment_restore_error"] = type(exc).__name__
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
