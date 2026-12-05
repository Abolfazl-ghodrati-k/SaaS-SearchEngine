"""Cross-cutting release gates over real PostgreSQL and every public API route."""

import os
import re
import signal
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_compiled_index_construction import recover_index, request_index, setup_generation, take
from test_generation_rollback import (
    finish_rollback,
    get_rollback,
    request_rollback,
    retained_target,
)
from test_indexing import indexing as indexing
from test_plan_generation_activation import (
    get_activation,
    pass_validation,
    request_activation,
    take_activation,
)
from test_projection import projection as projection

from search_platform.canonical_acceptance.service import accept_item
from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import ItemCreate
from search_platform.indexing import plan_activation, rollback
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.infrastructure.database import SCHEMA_REVISION, build_engine
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.main import app
from search_platform.tenancy.authentication import verify_bearer


def test_every_public_operation_requires_authentication():
    public_operations = {
        ("post", "/v1/admin/auth/invitations/inspect"),
        ("post", "/v1/admin/auth/set-password"),
        ("post", "/v1/admin/auth/login"),
        ("post", "/v1/admin/auth/refresh"),
        ("post", "/v1/auth/signup"),
        ("post", "/v1/auth/email/verification-request"),
        ("post", "/v1/auth/email/verify"),
        ("post", "/v1/auth/login"),
        ("post", "/v1/auth/refresh"),
        ("post", "/v1/auth/password/forgot"),
        ("post", "/v1/auth/password/reset"),
        ("get", "/v1/billing/tariff"),
        ("get", "/v1/agreements/current"),
    }
    # Administrator handlers authenticate after FastAPI validates their inputs.
    user = {"email": "qa@example.test", "display_name": "QA fixture"}
    admin_bodies = {
        ("post", "/v1/admin/administrators/invitations"): {**user, "access_level": "viewer"},
        ("post", "/v1/admin/administrators/access"): {
            "admin_id": str(uuid4()),
            "access_level": "viewer",
            "active": True,
        },
        ("post", "/v1/admin/users"): {**user, "password": "Synthetic test password"},
        ("post", "/v1/admin/users/{tenant_id}"): {**user, "active": True},
        ("post", "/v1/admin/users/{tenant_id}/wallet-adjustments"): {
            "operation_id": str(uuid4()),
            "amount_rial": 1,
            "reason": "Synthetic test",
        },
    }
    auth_headers = ({}, {"Authorization": "Bearer invalid"})
    with TestClient(app) as client:
        operations = 0
        for template, methods in app.openapi()["paths"].items():
            if not template.startswith("/v1/"):
                continue
            path = (
                "/v1/admin/users"
                if template == "/v1/admin/{collection}"
                else re.sub(r"\{[^}]+\}", str(uuid4()), template)
            )
            admin = template.startswith("/v1/admin/")
            for method in methods:
                operation = (method, template)
                if operation in public_operations:
                    continue
                for headers in auth_headers:
                    response = client.request(
                        method, path, json=admin_bodies.get(operation, {}), headers=headers
                    )
                    assert response.status_code == 401, (method, template, response.text)
                    assert response.json()["error"]["code"] == (
                        "ADMIN_AUTH_REQUIRED" if admin else "AUTHENTICATION_FAILED"
                    )
                operations += 1
        assert operations > 0
        for headers in auth_headers:
            for path, extra in [
                ("/v1/admin/auth/invitations/inspect", {}),
                ("/v1/admin/auth/set-password", {"password": "Synthetic test password"}),
            ]:
                response = client.post(path, json={"token": "x" * 64, **extra}, headers=headers)
                assert response.status_code == 400, (path, response.text)
                assert response.json()["error"]["code"] == "INVALID_INVITATION"


def test_all_runtime_accessible_data_tables_have_forced_rls():
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        with admin.connect() as connection:
            assert (
                connection.execute(
                    text("""SELECT rolname FROM pg_roles
                  WHERE rolname IN ('search_app','search_worker') AND (rolsuper OR rolbypassrls)""")
                ).all()
                == []
            )
            for role in ("search_app", "search_worker"):
                assert (
                    connection.execute(
                        text("""SELECT c.relname FROM pg_class c
                      WHERE c.relnamespace='platform'::regnamespace AND c.relkind IN ('r','p')
                        AND (has_table_privilege(:role,c.oid,'SELECT,INSERT,UPDATE,DELETE')
                          OR has_any_column_privilege(:role,c.oid,'SELECT,INSERT,UPDATE'))
                        AND NOT (c.relrowsecurity AND c.relforcerowsecurity)"""),
                        {"role": role},
                    ).all()
                    == []
                )
    finally:
        admin.dispose()


def crash_worker(fixture, mode, stage):
    process = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("release_crash_probe.py"))],
        env={
            **os.environ,
            "RELEASE_CRASH_MODE": mode,
            "RELEASE_CRASH_STAGE": stage,
            "RELEASE_CRASH_TENANT": fixture["tenants"][0],
        },
        timeout=30,
        capture_output=True,
        text=True,
    )
    assert process.returncode == -signal.SIGKILL, process.stderr


def expire_work(fixture, table):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text(
                f"UPDATE platform.{table} SET lease_until=clock_timestamp()-interval '1 second', "
                "next_attempt_at=clock_timestamp() WHERE tenant_id=:tenant AND lease_token IS NOT NULL"
            ),
            {"tenant": fixture["tenants"][0]},
        )


def test_killed_compiled_creator_recovers_owned_index_without_duplicate_transition(indexing):
    generation = setup_generation(indexing)
    assert request_index(indexing).status_code == 202
    crash_worker(indexing, "construction", "after_create")
    assert recover_index(indexing).json()["status"] == "constructing"
    resource = indexing["adapter"].request("GET", f"/{generation['physical_index']}").json()
    physical_uuid = resource[generation["physical_index"]]["settings"]["index"]["uuid"]
    expire_work(indexing, "generation_index_construction")
    assert compiled_index_construction.process(
        indexing["worker"], indexing["adapter"], take(indexing)
    )
    assert recover_index(indexing).json()["status"] == "completed"
    resource = indexing["adapter"].request("GET", f"/{generation['physical_index']}").json()
    assert resource[generation["physical_index"]]["settings"]["index"]["uuid"] == physical_uuid
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT version FROM platform.search_generation WHERE generation_id=:g"),
                {"g": generation["generation_id"]},
            ).scalar_one()
            == 2
        )


@pytest.mark.parametrize("stage", ["before_commit", "after_commit"])
def test_killed_activation_has_one_atomic_serving_result(indexing, stage):
    generation, _ = pass_validation(indexing)
    assert request_activation(indexing).status_code == 202
    crash_worker(indexing, "activation", stage)
    if stage == "before_commit":
        assert get_activation(indexing).json()["status"] == "activating"
        with indexing["admin"].connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                    ),
                    {"t": indexing["tenants"][0]},
                ).scalar_one()
                == 0
            )
        expire_work(indexing, "plan_generation_activation")
        assert (
            plan_activation.process(
                indexing["worker"], indexing["adapter"], take_activation(indexing)
            )
            == "active"
        )
    assert get_activation(indexing).json()["status"] == "active"
    assert request_activation(indexing).json()["duplicate"] is True
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text(
                "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
            ),
            {"t": indexing["tenants"][0]},
        ).scalar_one() == UUID(generation["generation_id"])


@pytest.mark.parametrize("stage", ["before_commit", "after_commit"])
def test_killed_rollback_keeps_serving_and_result_atomic(indexing, stage):
    target, _, source = retained_target(indexing)
    response, identifier = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    for _ in range(20):
        if get_rollback(indexing, identifier).json()["phase"] == "commit":
            break
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.generation_rollback SET next_attempt_at=clock_timestamp() WHERE tenant_id=:t"
                ),
                {"t": indexing["tenants"][0]},
            )
        work = rollback.claim(indexing["worker"], indexing["tenants"][0], "release-drain")
        assert work is not None
        rollback.process(indexing["worker"], indexing["adapter"], work)
        while work := claim_index(indexing["worker"], indexing["tenants"][0], "release-index"):
            assert process_index(indexing["worker"], indexing["adapter"], work)
    assert get_rollback(indexing, identifier).json()["phase"] == "commit"
    crash_worker(indexing, "rollback", stage)
    if stage == "before_commit":
        assert get_rollback(indexing, identifier).json()["status"] == "rolling_back"
        with indexing["admin"].connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                    ),
                    {"t": indexing["tenants"][0]},
                ).scalar_one()
                == source
            )
        expire_work(indexing, "generation_rollback")
        assert finish_rollback(indexing, identifier)["status"] == "rolled_back"
    assert get_rollback(indexing, identifier).json()["status"] == "rolled_back"
    assert (
        request_rollback(indexing, target["generation_id"], identifier)[0].json()["duplicate"]
        is True
    )
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text(
                "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
            ),
            {"t": indexing["tenants"][0]},
        ).scalar_one() == UUID(target["generation_id"])


def test_real_database_connection_termination_rolls_back_acceptance_and_allows_retry(setup):
    engine = setup["client"].app.state.engine
    terminated = False

    def terminate(connection, cursor, statement, parameters, context, executemany):
        nonlocal terminated
        if not terminated and "INSERT INTO platform.mutation_receipt" in statement:
            terminated = True
            with setup["admin"].connect() as admin_connection:
                assert admin_connection.execute(
                    text("SELECT pg_terminate_backend(:pid)"),
                    {"pid": cursor.connection.info.backend_pid},
                ).scalar_one()

    event.listen(engine, "after_cursor_execute", terminate)
    try:
        response = post(setup)
        assert terminated
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "DURABILITY_UNAVAILABLE"
    finally:
        event.remove(engine, "after_cursor_execute", terminate)
    with setup["admin"].connect() as connection:
        for table in ("canonical_item", "mutation_receipt", "mutation_journal", "outbox"):
            assert (
                connection.execute(
                    text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:t"),
                    {"t": setup["tenants"][0]},
                ).scalar_one()
                == 0
            )
    assert post(setup).status_code == 202
    assert post(setup).status_code == 200


def test_privileged_functions_are_private_and_pin_search_path():
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        with admin.connect() as connection:
            functions = connection.execute(
                text("""SELECT proname,proconfig,has_function_privilege('public',oid,'EXECUTE')
                  FROM pg_proc WHERE pronamespace='platform'::regnamespace AND prosecdef""")
            ).all()
            assert functions
            for name, configuration, public_execute in functions:
                assert not public_execute, name
                assert set(configuration or ()) & {
                    "search_path=pg_catalog, platform",
                    "search_path=pg_catalog, pg_temp",
                }, name
            assert connection.execute(
                text("""SELECT has_schema_privilege('search_app','platform','CREATE'),
                  has_schema_privilege('search_worker','platform','CREATE')""")
            ).one() == (False, False)
    finally:
        admin.dispose()


def test_client_wait_deadline_rolls_back_acceptance_and_replaces_pool_connection(
    setup, monkeypatch
):
    from search_platform.infrastructure import database

    engine = setup["client"].app.state.engine
    real_clock = database.monotonic
    clock = iter((0.0, 6.0))
    armed = [False]

    def expire(connection, cursor, statement, parameters, context, executemany):
        if not armed[0] and "INSERT INTO platform.mutation_receipt" in statement:
            armed[0] = True
            monkeypatch.setattr(database, "monotonic", lambda: next(clock, 6.0))

    event.listen(engine, "before_cursor_execute", expire)
    try:
        response = post(setup)
        assert armed[0] and response.status_code == 503, response.text
    finally:
        monkeypatch.setattr(database, "monotonic", real_clock)
        event.remove(engine, "before_cursor_execute", expire)
    with setup["admin"].connect() as connection:
        for table in ("canonical_item", "mutation_receipt", "mutation_journal", "outbox"):
            assert (
                connection.execute(
                    text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:t"),
                    {"t": setup["tenants"][0]},
                ).scalar_one()
                == 0
            )
    assert post(setup).status_code == 202
    assert post(setup).status_code == 200


def schema_inventory(connection):
    queries = {
        "relations": """SELECT relname,relkind,relrowsecurity,relforcerowsecurity,relacl::text
          FROM pg_class WHERE relnamespace='platform'::regnamespace ORDER BY relname""",
        "columns": """SELECT c.relname,a.attname,format_type(a.atttypid,a.atttypmod),
          a.attnotnull,a.attacl::text,pg_get_expr(d.adbin,d.adrelid)
          FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
          LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
          WHERE c.relnamespace='platform'::regnamespace AND a.attnum>0 AND NOT a.attisdropped
          ORDER BY c.relname,a.attnum""",
        "constraints": """SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid)
          FROM pg_constraint WHERE connamespace='platform'::regnamespace
          ORDER BY conrelid::regclass::text,conname""",
        "indexes": """SELECT tablename,indexname,indexdef FROM pg_indexes
          WHERE schemaname='platform' ORDER BY tablename,indexname""",
        "policies": """SELECT tablename,policyname,permissive,roles::text,cmd,qual,with_check
          FROM pg_policies WHERE schemaname='platform' ORDER BY tablename,policyname""",
        "functions": """SELECT proname,pg_get_function_identity_arguments(oid),
          pg_get_functiondef(oid),proacl::text FROM pg_proc
          WHERE pronamespace='platform'::regnamespace
          ORDER BY proname,pg_get_function_identity_arguments(oid)""",
        "triggers": """SELECT tgrelid::regclass::text,tgname,pg_get_triggerdef(oid)
          FROM pg_trigger WHERE NOT tgisinternal AND tgrelid IN
            (SELECT oid FROM pg_class WHERE relnamespace='platform'::regnamespace)
          ORDER BY tgrelid::regclass::text,tgname""",
    }
    return {
        name: [tuple(row) for row in connection.execute(text(sql))] for name, sql in queries.items()
    }


def test_previous_canonical_state_upgrade_and_empty_roundtrip_have_no_schema_drift(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    runtime_url = make_url(os.environ["DATABASE_URL"])
    monkeypatch.setenv("WORKER_DB_PASSWORD", make_url(os.environ["TEST_WORKER_URL"]).password)
    databases = ["release_migration_" + uuid4().hex for _ in range(2)]
    engines = [create_engine(admin.url.set(database=name)) for name in databases]
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            for name in databases:
                connection.execute(text(f'CREATE DATABASE "{name}"'))
        monkeypatch.setenv("DATABASE_URL", engines[0].url.render_as_string(hide_password=False))
        command.upgrade(config, "head")
        with engines[0].connect() as connection:
            expected = schema_inventory(connection)
        command.downgrade(config, "0103")
        command.upgrade(config, "head")
        with engines[0].connect() as connection:
            assert schema_inventory(connection) == expected
        with pytest.raises(
            RuntimeError, match="Administrator access and invitation history must be retained"
        ):
            command.downgrade(config, "0089")
        with engines[0].connect() as connection:
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == SCHEMA_REVISION
            )
            assert schema_inventory(connection) == expected

        monkeypatch.setenv("DATABASE_URL", engines[1].url.render_as_string(hide_password=False))
        command.upgrade(config, "0028")
        tenant = "release-upgrade-" + uuid4().hex
        principal, version = provision(engines[1], tenant, "source")
        settings = Settings()
        claims = verify_bearer(
            "Bearer " + issue_token(settings, tenant, "source", principal, version), settings
        )
        runtime = build_engine(
            Settings(
                database_url=runtime_url.set(database=databases[1]).render_as_string(
                    hide_password=False
                )
            )
        )
        try:
            result = accept_item(
                runtime, claims, ItemCreate.model_validate(body()), "upgrade-probe"
            )
        finally:
            runtime.dispose()
        with engines[1].connect() as connection:
            before = {
                table: connection.execute(text(f"SELECT to_jsonb(t) FROM platform.{table} t")).all()
                for table in ("canonical_item", "mutation_receipt", "mutation_journal", "outbox")
            }
        command.upgrade(config, "head")
        with engines[1].connect() as connection:
            assert schema_inventory(connection) == expected
            for table, rows in before.items():
                after = connection.execute(
                    text(f"SELECT to_jsonb(t) FROM platform.{table} t")
                ).all()
                assert len(after) == len(rows)
                for old_row, new_row in zip(rows, after, strict=True):
                    assert {key: new_row[0][key] for key in old_row[0]} == old_row[0]
                    assert all(
                        value is None for key, value in new_row[0].items() if key not in old_row[0]
                    )
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == SCHEMA_REVISION
            )
        assert result.status == "accepted"
    finally:
        for engine in engines:
            engine.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            for name in databases:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
