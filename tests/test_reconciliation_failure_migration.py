"""Upgrade legacy reconciliation evidence without silently reopening work."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_acceptance import body

from search_platform.canonical_acceptance.service import accept_item
from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import ItemCreate
from search_platform.infrastructure.database import SCHEMA_REVISION
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.reconciliation.store import request_items
from search_platform.tenancy.authentication import verify_bearer


def test_legacy_failure_migration_preserves_history_and_quarantines(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "reconciliation_failure_" + uuid4().hex
    scratch = create_engine(admin.url.set(database=database))
    app = create_engine(create_engine(os.environ["DATABASE_URL"]).url.set(database=database))
    worker = create_engine(create_engine(os.environ["TEST_WORKER_URL"]).url.set(database=database))
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", scratch.url.render_as_string(hide_password=False))
        command.upgrade(config, "0070")
        tenant = "reconciliation-failure-migration"
        principal, version = provision(scratch, tenant, "source")
        settings = Settings()
        claims = verify_bearer(
            "Bearer " + issue_token(settings, tenant, "source", principal, version), settings
        )
        items = ["healthy", "retry_wait", "quarantined", "pending"]
        for item in items:
            accept_item(
                app,
                claims,
                ItemCreate.model_validate(body(event_id=item, entity={"type": "item", "id": item})),
                item,
            )
        assert request_items(worker, tenant, "source", items) == 4
        with scratch.begin() as connection:
            connection.execute(
                text("""UPDATE platform.reconciliation_work SET state=item_id,
                  attempts=CASE WHEN item_id='pending' THEN 0 ELSE 40 END,
                  completed_at=CASE WHEN item_id IN ('healthy','quarantined')
                    THEN clock_timestamp() ELSE NULL END,
                  last_error_code=CASE WHEN item_id='pending' THEN NULL ELSE 'ENGINE_UNAVAILABLE' END,
                  first_failure_at=CASE WHEN item_id='pending' THEN NULL ELSE clock_timestamp() END,
                  last_failure_at=CASE WHEN item_id='pending' THEN NULL ELSE clock_timestamp() END""")
            )
            before = {
                row["item_id"]: dict(row)
                for row in connection.execute(
                    text("SELECT * FROM platform.reconciliation_work")
                ).mappings()
            }
        command.upgrade(config, "head")
        with scratch.connect() as connection:
            after = {
                row["item_id"]: dict(row)
                for row in connection.execute(
                    text("SELECT * FROM platform.reconciliation_work")
                ).mappings()
            }
            assert connection.execute(
                text(
                    "SELECT relforcerowsecurity FROM pg_class WHERE oid='platform.reconciliation_work'::regclass"
                )
            ).scalar_one()
        for item, previous in before.items():
            current = dict(after[item])
            assert current.pop("consecutive_failures") == (
                8 if item in ("retry_wait", "quarantined") else 0
            )
            assert current == previous
        # Downgrade must not silently destroy newly meaningful failure evidence.
        with pytest.raises(DBAPIError, match="Retain reconciliation failure-streak evidence"):
            command.downgrade(config, "0070")
        with scratch.connect() as connection:
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == SCHEMA_REVISION
            )
        with worker.begin() as connection:
            connection.execute(
                text("SELECT set_config('app.tenant_id',:tenant,true)"), {"tenant": tenant}
            )
            assert (
                connection.execute(
                    text("SELECT count(*) FROM platform.reconciliation_work")
                ).scalar_one()
                == 4
            )
            connection.execute(text("SELECT set_config('app.tenant_id','other-tenant',true)"))
            assert (
                connection.execute(
                    text("SELECT count(*) FROM platform.reconciliation_work")
                ).scalar_one()
                == 0
            )
        with scratch.begin() as connection:
            connection.execute(text("DELETE FROM platform.reconciliation_work"))
        command.downgrade(config, "0070")
        command.upgrade(config, "head")
    finally:
        app.dispose()
        worker.dispose()
        scratch.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
