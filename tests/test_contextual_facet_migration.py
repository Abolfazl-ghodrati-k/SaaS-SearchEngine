"""Real additive roundtrip and exact 0084 restoration with forced RLS/grants."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from search_platform.infrastructure.local_provision import provision

pytestmark = pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")


def test_roundtrip_actual_0084_and_privileges(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "impl02b_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0084")
        principal, version = provision(isolated, "migration-owner", "source")
        parameters = {"g": uuid4(), "p": principal, "v": version}
        with isolated.begin() as c:
            c.execute(
                text("""INSERT INTO platform.indexed_search_session
              (tenant_id,source_id,token_hash,principal_id,credential_version,generation_id,generation_version,generation_epoch,
               compiled_semantic_digest,request_hash,security_hash,pit_id,frozen_at,expires_at)
              VALUES('migration-owner','source',repeat('a',64),:p,:v,:g,1,1,
               'sha256:'||repeat('a',64),repeat('a',64),repeat('a',64),'synthetic-legacy-pit',clock_timestamp(),clock_timestamp()+interval '110 seconds')"""),
                parameters,
            )
            c.execute(
                text(
                    "INSERT INTO platform.indexed_search_boundary VALUES('migration-owner','source',repeat('a',64),1,'[1,2]'::jsonb)"
                )
            )
            legacy = c.execute(
                text("SELECT to_jsonb(s) FROM platform.indexed_search_session s")
            ).scalar_one()
            c.execute(
                text("""INSERT INTO platform.search_request_lease(token,tenant_id,source_id,principal_id,credential_version,expires_at,indexed_request)
              VALUES(:lease,'migration-owner','source',:p,:v,clock_timestamp()+interval '60 seconds',true)"""),
                {**parameters, "lease": uuid4()},
            )
        with pytest.raises(DBAPIError, match="Drain indexed requests"):
            command.upgrade(config, "0085")
        with isolated.begin() as c:
            assert c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0084"
            c.execute(text("DELETE FROM platform.search_request_lease"))
        signatures = [
            "acquire_indexed_budget(uuid,jsonb)",
            "finalize_indexed_request(uuid,text,jsonb)",
            "persist_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer)",
            "persist_admitted_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer,uuid)",
        ]
        with isolated.connect() as c:
            originals = {
                s: c.execute(
                    text("SELECT pg_get_functiondef(CAST(:s AS regprocedure))"),
                    {"s": "platform." + s},
                ).scalar_one()
                for s in signatures
            }
        for _ in range(2):
            command.upgrade(config, "0085")
            with isolated.begin() as c:
                assert (
                    c.execute(
                        text(
                            "SELECT to_jsonb(s)-ARRAY['search_contract','contextual_compilation_id','contextual_policy_revision','contextual_policy_digest','contextual_request','contextual_policy_binding'] FROM platform.indexed_search_session s"
                        )
                    ).scalar_one()
                    == legacy
                )
                assert c.execute(
                    text("SELECT boundary FROM platform.indexed_search_boundary")
                ).scalar_one() == [1, 2]
                with pytest.raises(DBAPIError), c.begin_nested():
                    c.execute(
                        text("UPDATE platform.indexed_search_session SET indexed_item_total=3")
                    )
                assert c.execute(
                    text(
                        "SELECT bool_and(relrowsecurity AND relforcerowsecurity) FROM pg_class WHERE relname IN ('contextual_facet_policy_revision','contextual_facet_policy_head','indexed_facet_boundary')"
                    )
                ).scalar_one()
                assert not c.execute(
                    text(
                        "SELECT has_table_privilege('search_app','platform.indexed_facet_boundary','UPDATE') OR has_table_privilege('search_app','platform.contextual_facet_policy_revision','DELETE') OR has_table_privilege('search_worker','platform.contextual_facet_policy_head','SELECT')"
                    )
                ).scalar_one()
                for name in (
                    "finalize_indexed_request",
                    "finalize_contextual_request",
                    "validate_contextual_operation",
                ):
                    assert c.execute(
                        text(
                            "SELECT prosecdef,proconfig,has_function_privilege('search_worker',oid,'EXECUTE') FROM pg_proc WHERE proname=:name"
                        ),
                        {"name": name},
                    ).one() == (False, ["search_path=pg_catalog, pg_temp"], False)
                c.execute(text("SET LOCAL ROLE search_app"))
                assert (
                    c.execute(
                        text("SELECT count(*) FROM platform.contextual_facet_policy_revision")
                    ).scalar_one()
                    == 0
                )
                assert (
                    c.execute(
                        text(
                            "SELECT platform.validate_contextual_operation(NULL,CAST(:o AS jsonb))"
                        ),
                        {"o": "{}"},
                    ).scalar_one()
                    is False
                )
            command.downgrade(config, "0084")
            with isolated.connect() as c:
                assert (
                    c.execute(
                        text("SELECT to_jsonb(s) FROM platform.indexed_search_session s")
                    ).scalar_one()
                    == legacy
                )
                assert all(
                    c.execute(
                        text("SELECT pg_get_functiondef(CAST(:s AS regprocedure))"),
                        {"s": "platform." + s},
                    ).scalar_one()
                    == originals[s]
                    for s in signatures
                )
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
