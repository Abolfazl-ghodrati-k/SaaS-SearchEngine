"""0082 is metadata-only, reversible, invoker-scoped and private."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")


def test_upgrade_downgrade_preserves_existing_schema_and_private_semantics(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "phase2_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    inventory = text(
        "SELECT oid::regclass::text,relrowsecurity,relforcerowsecurity,relacl::text FROM pg_class WHERE relnamespace='platform'::regnamespace ORDER BY 1"
    )
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0081")
        with isolated.connect() as c:
            before = c.execute(inventory).all()
        for _ in range(2):
            command.upgrade(config, "0082")
            with isolated.connect() as c:
                assert c.execute(inventory).all() == before
                fn = c.execute(
                    text(
                        "SELECT prosecdef,provolatile,proconfig,has_function_privilege('search_worker',oid,'EXECUTE'),has_function_privilege('search_app',oid,'EXECUTE') FROM pg_proc WHERE proname='persist_indexed_cursor'"
                    )
                ).one()
                assert fn == (False, "v", ["search_path=pg_catalog, pg_temp"], False, True)
                assert (
                    c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    == "0082"
                )
            command.downgrade(config, "0081")
            with isolated.connect() as c:
                assert c.execute(inventory).all() == before
                assert (
                    c.execute(
                        text("SELECT count(*) FROM pg_proc WHERE proname='persist_indexed_cursor'")
                    ).scalar_one()
                    == 0
                )
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
