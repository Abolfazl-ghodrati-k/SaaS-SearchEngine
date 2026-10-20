"""0083 is metadata-only, reversible, invoker-scoped and private."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")


def test_snapshot_migration_preserves_rls_privileges_and_old_helper(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "phase35_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    inventory = text(
        "SELECT oid::regclass::text,relrowsecurity,relforcerowsecurity,relacl::text FROM pg_class WHERE relnamespace='platform'::regnamespace ORDER BY 1"
    )
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0082")
        with isolated.connect() as c:
            before = c.execute(inventory).all()
        for _ in range(2):
            command.upgrade(config, "0083")
            with isolated.connect() as c:
                assert c.execute(inventory).all() == before
                fn = c.execute(
                    text(
                        "SELECT prosecdef,provolatile,proconfig,has_function_privilege('search_worker',oid,'EXECUTE'),has_function_privilege('search_app',oid,'EXECUTE') FROM pg_proc WHERE proname='persist_indexed_cursor'"
                    )
                ).one()
                assert fn == (False, "v", ["search_path=pg_catalog, pg_temp"], False, True)
                column = c.execute(
                    text(
                        "SELECT data_type FROM information_schema.columns WHERE table_schema='platform' AND table_name='indexed_search_session' AND column_name='facet_snapshot'"
                    )
                ).scalar_one()
                assert column == "jsonb"
                assert (
                    c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    == "0083"
                )
            command.downgrade(config, "0082")
            with isolated.connect() as c:
                assert c.execute(inventory).all() == before
                assert (
                    c.execute(
                        text("SELECT count(*) FROM pg_proc WHERE proname='persist_indexed_cursor'")
                    ).scalar_one()
                    == 1
                )
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
