import os
import subprocess
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

admin = create_engine(os.environ["TEST_ADMIN_URL"])
name = "retention_candidate_" + uuid4().hex
try:
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    for key in ("DATABASE_URL", "TEST_ADMIN_URL", "TEST_WORKER_URL"):
        os.environ[key] = (
            make_url(os.environ[key]).set(database=name).render_as_string(hide_password=False)
        )
    environment = dict(os.environ)
    environment["DATABASE_URL"] = environment["TEST_ADMIN_URL"]
    subprocess.run(["alembic", "upgrade", "head"], env=environment, check=True)
    modules = ["tests/test_kafka_retention.py"]
    if os.environ.get("RETENTION_BROAD") == "true":
        modules += [
            "tests/test_kafka_transport.py",
            "tests/test_kafka_operations.py",
            "tests/test_kafka_integration.py",
            "tests/test_kafka_generation_deferral.py",
            "tests/test_kafka_poison.py",
            "tests/test_indexed_budget_transactions.py",
            "tests/test_rich_migration_history.py",
            "tests/test_reconciliation_failure_migration.py",
            "tests/test_json_database_decoder.py",
            "tests/test_generation_rollback.py",
            "tests/test_reverse_reconciliation.py",
        ]
    if os.environ.get("KAFKA_TEST_ENABLED") == "1" and os.environ.get("RETENTION_BROAD") != "true":
        modules += [
            "tests/test_kafka_integration.py::test_real_broker_ack_and_projection_delivery",
            "tests/test_kafka_integration.py::test_publisher_crash_after_broker_ack_replays_same_event_without_duplicate_projection",
            "tests/test_kafka_integration.py::test_live_group_lag_probe_matches_committed_broker_watermarks",
            "tests/test_outbox_identity_migration.py",
        ]
    subprocess.run(["pytest", "-q", "-p", "no:cacheprovider"] + modules, check=True)

finally:
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()
