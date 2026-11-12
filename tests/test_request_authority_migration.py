"""0084 roundtrip uses only isolated databases and the real application role."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")


def test_request_authority_migration_roundtrip_and_capability_privileges(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "impl01_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0083")
        with isolated.connect() as c:
            original = c.execute(
                text("SELECT pg_get_functiondef('platform.acquire_search_budget()'::regprocedure)")
            ).scalar_one()
            persistence = c.execute(
                text(
                    "SELECT pg_get_functiondef('platform.persist_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer)'::regprocedure)"
                )
            ).scalar_one()
        for _ in range(2):
            command.upgrade(config, "0084")
            with isolated.begin() as c:
                row = c.execute(
                    text("""SELECT prosecdef,provolatile,proconfig,
                  has_function_privilege('search_worker',oid,'EXECUTE'),
                  has_function_privilege('search_app',oid,'EXECUTE') FROM pg_proc
                  WHERE proname='persist_admitted_indexed_cursor'""")
                ).one()
                assert row == (False, "v", ["search_path=pg_catalog, pg_temp"], False, True)
                assert (
                    c.execute(
                        text("""SELECT prosecdef,provolatile,proconfig,
                  has_function_privilege('search_worker',oid,'EXECUTE'),
                  has_function_privilege('search_app',oid,'EXECUTE') FROM pg_proc
                  WHERE proname='finalize_indexed_request'""")
                    ).one()
                    == row
                )
                assert (
                    c.execute(
                        text(
                            "SELECT pg_get_functiondef('platform.persist_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer)'::regprocedure)"
                        )
                    ).scalar_one()
                    == persistence
                )
                assert c.execute(
                    text("""SELECT bool_and(relrowsecurity AND relforcerowsecurity)
                  FROM pg_class WHERE relname IN ('indexed_search_session','indexed_search_group',
                    'indexed_search_boundary','search_request_lease')""")
                ).scalar_one()
                c.execute(text("SET LOCAL ROLE search_app"))
                assert (
                    c.execute(
                        text("SELECT platform.resume_indexed_request(:lease)"), {"lease": uuid4()}
                    ).scalar_one()
                    is False
                )
                assert (
                    c.execute(
                        text("SELECT count(*) FROM platform.indexed_search_session")
                    ).scalar_one()
                    == 0
                )
                assert not c.execute(
                    text(
                        "SELECT has_table_privilege(current_user,'platform.search_request_lease','SELECT')"
                    )
                ).scalar_one()
            command.downgrade(config, "0083")
            with isolated.connect() as c:
                assert (
                    c.execute(
                        text(
                            "SELECT pg_get_functiondef('platform.acquire_search_budget()'::regprocedure)"
                        )
                    ).scalar_one()
                    == original
                )
                assert (
                    c.execute(
                        text(
                            "SELECT pg_get_functiondef('platform.persist_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer)'::regprocedure)"
                        )
                    ).scalar_one()
                    == persistence
                )
                assert not c.execute(
                    text(
                        "SELECT EXISTS(SELECT FROM pg_proc WHERE proname='resume_indexed_request')"
                    )
                ).scalar_one()
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
