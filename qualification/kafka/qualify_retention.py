"""Freeze candidate0081 and test disposable SQL state; never migrate the pilot."""

import argparse
import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import ROOT, SMOKE, TEST


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--broad", action="store_true")
    parser.add_argument("--real-broker", action="store_true")
    args = parser.parse_args()
    if not args.label.isdigit():
        parser.error("Use a new numeric evidence label")
    out = ROOT / ("docs/architecture/kafka-search-migration/evidence/T03/retention" + args.label)
    out.mkdir(parents=True, exist_ok=False)
    candidate = ROOT / "qualification/kafka/candidates/transport_retention"
    frozen = ROOT / ("qualification/kafka/.runtime/retention-candidate/frozen" + args.label)
    frozen.mkdir(parents=True, exist_ok=False)
    for source in candidate.glob("*.py"):
        shutil.copyfile(source, frozen / source.name)
    shutil.copyfile(
        ROOT / "tests/test_outbox_identity_migration.py",
        frozen / "test_outbox_identity_migration.py",
    )
    source = ROOT / "src/search_platform/infrastructure/database.py"
    text = source.read_text()
    if 'SCHEMA_REVISION = "0080"' in text:
        source_head = "0080"
        text = text.replace('SCHEMA_REVISION = "0080"', 'SCHEMA_REVISION = "0081"')
    elif 'SCHEMA_REVISION = "0081"' in text:
        source_head = "0081"
    else:
        raise ValueError("Review the candidate overlay after a schema-head change")
    (frozen / "database.py").write_text(text)
    report = {
        "status": "starting",
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "retained_database_modified": False,
        "main_schema_head": source_head,
        "candidate_schema_head": "0081",
        "source_sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in frozen.glob("*.py")
        },
        "broad": args.broad,
        "real_broker": args.real_broker,
    }

    def save():
        (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(command, name, timeout=600):
        with (out / name).open("x") as log:
            subprocess.run(
                command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=timeout
            )

    fixture_broker = SMOKE + ["-f", str(ROOT / "qualification/kafka/compose.fixture-broker.yaml")]
    save()
    try:
        report["image_id"] = subprocess.check_output(
            ["docker", "image", "inspect", "search-platform-dev:local", "--format", "{{.Id}}"],
            text=True,
        ).strip()
        run(
            TEST
            + ["up", "-d", "--wait", "--wait-timeout", "300", "test-postgres", "test-opensearch"],
            "start.log",
        )
        if args.real_broker:
            run(
                fixture_broker + ["up", "-d", "--wait", "--wait-timeout", "300", "kafka"],
                "broker-start.log",
            )
            networks = json.loads(
                subprocess.check_output(
                    ["docker", "inspect", "search-kafka-smoke-kafka-1"], text=True
                )
            )[0]["NetworkSettings"]["Networks"]
            if any(name.startswith("search-pilot-") for name in networks):
                raise ValueError("Fixture broker must never join a retained pilot network")
            if "search-kafka-migration_default" not in networks:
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
                    "broker-network.log",
                )
            run(fixture_broker + ["run", "--rm", "--no-deps", "kafka-init"], "broker-init.log")
        report["status"] = "testing_scratch_database"
        save()
        command = TEST + ["run", "--rm", "--no-deps"]
        for filename, target in (
            (
                "0081_transport_history_retention.py",
                "migrations/versions/0081_transport_history_retention.py",
            ),
            ("test_kafka_retention.py", "tests/test_kafka_retention.py"),
            ("database.py", "src/search_platform/infrastructure/database.py"),
            ("run_inside.py", "retention_run.py"),
            ("test_outbox_identity_migration.py", "tests/test_outbox_identity_migration.py"),
        ):
            command += ["-v", str(frozen / filename) + ":/app/" + target + ":ro"]
        if args.broad:
            command += ["-e", "RETENTION_BROAD=true"]
        if args.real_broker:
            command += ["-e", "KAFKA_TEST_ENABLED=1", "-e", "KAFKA_BOOTSTRAP_SERVERS=kafka:9092"]
        run(command + ["tests", "python", "/app/retention_run.py"], "focused.log", 3600)
        report["status"] = "passed"
    except Exception as exc:
        report.update(status="failed", error_type=type(exc).__name__, reason=str(exc))
        raise
    finally:
        try:
            run(TEST + ["stop", "test-postgres", "test-opensearch"], "stop.log")
            if args.real_broker:
                run(fixture_broker + ["stop", "kafka"], "broker-stop.log")
        except Exception as exc:
            report["environment_restore_error"] = type(exc).__name__
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
