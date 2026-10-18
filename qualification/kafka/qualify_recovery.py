"""One-shot isolated poison recovery and managed shadow runtime qualification."""

import hashlib
import json
import shutil
import subprocess
import time
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import AUDIT, PILOT, ROOT, SMOKE, TEST

EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/T04/recovery1"
PRIOR = (
    ROOT
    / "docs/architecture/kafka-search-migration/evidence/T09/retry1/deferred-qualification.json"
)
CANDIDATE = ROOT / "qualification/kafka/.runtime/poison-fix"


def main():
    EVIDENCE.mkdir(parents=True, exist_ok=False)
    report = {"started_utc": datetime.now(timezone.utc).isoformat(), "status": "waiting_for_0080"}
    changed = False

    def save():
        (EVIDENCE / "result.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(arguments, filename, timeout=1200):
        with (EVIDENCE / filename).open("x") as output:
            subprocess.run(
                arguments,
                cwd=ROOT,
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=True,
            )

    save()
    try:
        deadline = time.monotonic() + 3600
        while time.monotonic() < deadline:
            prior = json.loads(PRIOR.read_text()) if PRIOR.exists() else {}
            if prior.get("finished_utc"):
                if prior.get("status") != "focused_0080_qualified" or prior.get(
                    "environment_restore_error"
                ):
                    raise ValueError("Fix prior lifecycle qualification failure before proceeding")
                break
            time.sleep(5)
        else:
            raise TimeoutError("Previous lifecycle gate not complete")
        files = sorted(
            p
            for directory in ("src", "tests", "migrations")
            for p in (ROOT / directory).rglob("*.py")
        )
        freeze = {
            "scope": "0080 focused qualification; full latest-source regression still due",
            "files": {
                str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files
            },
            "docker_image_id": subprocess.check_output(
                ["docker", "image", "inspect", "search-platform-dev:local", "--format", "{{.Id}}"],
                text=True,
            ).strip(),
        }
        (EVIDENCE / "freeze80.json").write_text(json.dumps(freeze, indent=2) + "\n")
        run(["docker", "pause", AUDIT], "audit-pause.log")
        run(PILOT + ["stop", "kafka"], "pilot-stop.log")
        changed = True
        run(SMOKE + ["up", "-d", "--wait", "--wait-timeout", "300", "kafka"], "smoke-start.log")
        for name in ("store", "worker", "publisher"):
            shutil.copyfile(
                CANDIDATE / (name + ".py"), ROOT / "src/search_platform/events" / (name + ".py")
            )
        shutil.copyfile(CANDIDATE / "test_kafka_poison.py", ROOT / "tests/test_kafka_poison.py")
        path = ROOT / "tests/test_kafka_transport.py"
        source = path.read_text()
        old = """    with pytest.raises(ValueError, match="PARTITION_KEY"):
        handle_message(client, Mock(), Mock(), Mock(), settings(), message, "worker")
    handler.assert_not_called()
    client.commit.assert_not_called()"""
        new = """    monkeypatch.setattr(worker, "publish", Mock())
    assert handle_message(client, Mock(), Mock(), Mock(), settings(), message, "worker")
    handler.assert_not_called()
    client.commit.assert_called_once_with(message=message, asynchronous=False)"""
        if source.count(old) != 1:
            raise ValueError("Expected key-corruption regression changed; review before applying")
        path.write_text(source.replace(old, new))
        report.update(status="source_applied", source_applied=True)
        save()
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
        run(["docker", "compose", "--env-file", ".env.example", "build", "api"], "build.log")
        report["status"] = "focused_running"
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
                "tests/test_kafka_poison.py",
                "tests/test_kafka_transport.py",
                "tests/test_kafka_integration.py",
                "tests/test_kafka_generation_deferral.py",
                "tests/test_kafka_operations.py",
            ],
            "focused.log",
            timeout=1200,
        )
        for script in ("shadow_probe", "consumer_crash_probe"):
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
                timeout=600,
            )
        report.update(
            status="focused_and_runtime_probes_passed",
            application_writers_started=False,
            normal_cutover=False,
            full_regression="still_required_after_remaining_engineering",
        )
        save()
    except Exception as exc:
        report.update(status="failed", error_type=type(exc).__name__, reason=str(exc))
        save()
        raise
    finally:
        if changed:
            try:
                run(TEST + ["stop", "test-postgres", "test-opensearch"], "tests-stop.log")
                run(SMOKE + ["stop", "kafka"], "smoke-stop.log")
                run(
                    PILOT + ["up", "-d", "--wait", "--wait-timeout", "300", "kafka"],
                    "pilot-resume.log",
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
            report["read_only_audit_resumed"] = True
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
