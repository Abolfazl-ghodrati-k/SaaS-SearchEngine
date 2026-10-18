"""Focused control-plane transaction qualification after the measured S1 failure."""

import json
import subprocess
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import AUDIT, ROOT, TEST


def main(label="1"):
    assert label.isdigit() and 1 <= int(label) <= 9
    out = ROOT / f"docs/architecture/kafka-search-migration/evidence/T06/control{label}"
    out.mkdir(parents=True, exist_ok=False)
    report = {"status": "starting", "started_utc": datetime.now(timezone.utc).isoformat()}

    def save():
        (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(command, name, timeout=600):
        with (out / name).open("x") as f:
            subprocess.run(
                command, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, check=True, timeout=timeout
            )

    save()
    paused = False
    try:
        state = subprocess.run(
            ["docker", "inspect", AUDIT, "--format", "{{.State.Running}} {{.State.Paused}}"],
            capture_output=True,
            text=True,
        )
        report["original_audit_container_state"] = (
            state.stdout.strip()
            if state.returncode == 0
            else "absent; inspect retained audit evidence separately"
        )
        if state.returncode == 0 and state.stdout.strip() == "true false":
            run(["docker", "pause", AUDIT], "audit-pause.log")
            paused = True
        elif state.returncode == 0 and state.stdout.strip() == "true true":
            raise ValueError("Another workflow already owns the paused audit")
        save()
        for args, name in (
            (
                ["format", "--check", "src", "tests", "migrations", "qualification/kafka"],
                "format.log",
            ),
            (["check", "src", "tests", "migrations", "qualification/kafka"], "lint.log"),
        ):
            run([str(ROOT / ".venv/bin/ruff")] + args, name)
        run([str(ROOT / ".venv/bin/mypy")], "mypy.log")
        run(["docker", "compose", "--env-file", ".env.example", "build", "api"], "build.log")
        report["image_id"] = subprocess.check_output(
            ["docker", "image", "inspect", "search-platform-dev:local", "--format", "{{.Id}}"],
            text=True,
        ).strip()
        run(
            TEST
            + ["up", "-d", "--wait", "--wait-timeout", "300", "test-postgres", "test-opensearch"],
            "test-start.log",
        )
        cleanup = """import sys
sys.path.insert(0,'/app/tests')
from uuid import UUID
from test_indexing import delete_fixture_indexes
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.opensearch import OpenSearch
adapter=OpenSearch(Settings())
try: delete_fixture_indexes(adapter,[UUID('03dcc964-5436-45fa-8557-422617212f7e')])
finally: adapter.close()
print('Known runtime2 test index removed with exact identity and absence confirmation')
"""
        run(
            TEST + ["run", "--rm", "--no-deps", "tests", "python", "-c", cleanup],
            "known-test-index-cleanup.log",
        )
        report["status"] = "focused_running"
        save()
        modules = [
            "tests/test_indexed_budget_transactions.py",
            "tests/test_indexed_search.py",
            "tests/test_indexed_grouping.py",
            "tests/test_indexed_expiry.py",
            "tests/test_kafka_integration.py",
            "tests/test_distributed_search_admission.py",
            "tests/test_rich_profile_search.py",
        ]
        run(
            TEST
            + ["run", "--rm", "--no-deps", "tests", "pytest", "-q", "-p", "no:cacheprovider"]
            + modules,
            "focused.log",
            timeout=1800,
        )
        report["status"] = "shadow_cleanup_inventory_running"
        save()
        run(
            TEST
            + [
                "run",
                "--rm",
                "--no-deps",
                "-v",
                str(ROOT / "qualification") + ":/qualification:ro",
                "tests",
                "python",
                "/qualification/kafka/shadow_probe.py",
            ],
            "shadow-inventory.log",
        )
        run(
            TEST
            + [
                "run",
                "--rm",
                "--no-deps",
                "-v",
                str(ROOT / "qualification") + ":/qualification:ro",
                "tests",
                "python",
                "/qualification/kafka/validity_probe.py",
            ],
            "validity-probe.log",
        )
        report.update(
            status="passed",
            normal_cutover=False,
            application_writers_started=False,
            full_regression="required_after_remaining_engineering",
        )
    except Exception as exc:
        report.update(status="failed", reason=str(exc), error_type=type(exc).__name__)
        raise
    finally:
        save()
        try:
            run(TEST + ["stop", "test-postgres", "test-opensearch"], "tests-stop.log")
        except Exception as exc:
            report["environment_restore_error"] = type(exc).__name__
        if paused:
            run(["docker", "unpause", AUDIT], "audit-resume.log")
            report["audit_resumed"] = True
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
