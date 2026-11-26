"""Run against a separately migrated customer test database, never a retained fixture."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool
from test_customer_accounts import balance, charge, headers
from test_customer_accounts import customer_env as customer_env

from search_platform.infrastructure.database import SCHEMA_REVISION


def make_key(env, account, **body):
    response = env["client"].post(
        "/v1/api-keys", headers=headers(account), json={"name": "Storefront", **body}
    )
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_create_use_tenant_isolation_revoke_and_secret_non_disclosure(customer_env):
    env = customer_env
    owner, other = env["register"](), env["register"]()
    key = make_key(env, owner, scopes=["catalog:read"])
    bearer = {"Authorization": "Bearer " + key["secret"]}
    status = env["client"].get("/v1/catalog/search-status", headers=bearer)
    assert status.status_code == 200, status.text
    listed = env["client"].get("/v1/api-keys", headers=headers(owner))
    assert listed.status_code == 200 and key["secret"] not in listed.text
    assert "secret_hash" not in listed.text
    assert env["client"].get("/v1/api-keys", headers=headers(other)).json() == []
    denied = env["client"].post(f"/v1/api-keys/{key['key_id']}/revoke", headers=headers(other))
    assert denied.status_code == 404
    assert env["client"].get("/v1/wallet", headers=bearer).status_code == 403
    assert env["client"].get("/v1/api-keys", headers=bearer).status_code == 403
    assert env["client"].post("/v1/search", headers=bearer, json={"q": "x"}).status_code == 403
    url = f"/v1/api-keys/{key['key_id']}/revoke"
    first = env["client"].post(url, headers=headers(owner))
    second = env["client"].post(url, headers=headers(owner))
    assert first.status_code == second.status_code == 200
    assert first.json()["revoked_at"] == second.json()["revoked_at"]
    assert key["secret"] not in first.text
    assert env["client"].get("/v1/catalog/search-status", headers=bearer).status_code == 401


def test_expired_disabled_source_and_wrong_secrets_fail(customer_env):
    env = customer_env
    owner = env["register"]()
    key = make_key(env, owner, scopes=["catalog:read"])
    url = "/v1/catalog/search-status"
    secret = key["secret"]
    changed = secret[:-1] + ("A" if secret[-1] != "A" else "B")
    assert env["client"].get(url, headers={"Authorization": "Bearer " + changed}).status_code == 401
    with env["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.customer_api_key SET created_at=clock_timestamp()-interval '2 days',expires_at=clock_timestamp()-interval '1 day' WHERE key_id=CAST(:id AS uuid)"
            ),
            {"id": key["key_id"]},
        )
    assert env["client"].get(url, headers={"Authorization": "Bearer " + secret}).status_code == 401
    key = make_key(env, owner, scopes=["catalog:read"])
    assert env["client"].post("/v1/auth/logout", headers=headers(owner)).status_code == 204
    # Machine credentials remain valid across dashboard session rotation.
    assert (
        env["client"].get(url, headers={"Authorization": "Bearer " + key["secret"]}).status_code
        == 200
    )
    with env["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.source_registration SET active=false WHERE tenant_id=:tenant"),
            {"tenant": owner["account"]["tenant_id"]},
        )
    assert (
        env["client"].get(url, headers={"Authorization": "Bearer " + key["secret"]}).status_code
        == 401
    )


def test_search_scope_preserves_prepaid_billing_and_cannot_access_wallet(customer_env):
    env = customer_env
    owner = env["register"]()
    key = make_key(env, owner)
    bearer = {"Authorization": "Bearer " + key["secret"], "Idempotency-Key": "key-search-0001"}
    # No agreement or wallet credit: resolving a valid key must not bypass billing.
    result = env["client"].post("/v1/search", headers=bearer, json={"q": "x", "size": 20})
    assert result.status_code in (402, 403), result.text
    assert result.json()["error"]["code"] in {"AGREEMENT_REQUIRED", "INSUFFICIENT_FUNDS"}


def test_downgrade_refuses_to_discard_key_history(customer_env, monkeypatch):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace

    env = customer_env
    owner = env["register"]()
    key = make_key(env, owner)
    path = Path(__file__).resolve().parents[1] / "migrations/versions/0100_customer_api_keys.py"
    spec = importlib.util.spec_from_file_location("key_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(DBAPIError, match="Preserve integration key history"):
        with env["admin"].begin() as connection:
            monkeypatch.setattr(module, "op", SimpleNamespace(execute=connection.exec_driver_sql))
            module.downgrade()
    listed = env["client"].get("/v1/api-keys", headers=headers(owner)).json()
    assert any(value["key_id"] == key["key_id"] for value in listed)


@pytest.mark.parametrize("legacy_revision", ["0091", "0092"])
def test_upgrade_original_customer_migration_history(legacy_revision, monkeypatch):
    admin_url = os.environ.get("ACCOUNT_TEST_ADMIN_URL") or os.environ.get("TEST_ADMIN_URL")
    if admin_url is None:
        pytest.skip("Isolated PostgreSQL administrator URL not configured")
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    with admin_engine.connect() as admin:
        database = "customer_migration_" + uuid4().hex
        admin.exec_driver_sql(f'CREATE DATABASE "{database}"')
        isolated = create_engine(admin.engine.url.set(database=database))
        try:
            monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
            config = Config("alembic.ini")
            config.set_main_option("path_separator", "os")
            scripts = ScriptDirectory.from_config(config)
            command.upgrade(config, "0090")
            # Reproduce the original branch's DDL without the later main revisions.
            with isolated.begin() as connection:
                with Operations.context(MigrationContext.configure(connection)):
                    scripts.get_revision("0100").module.upgrade()
                    if legacy_revision == "0092":
                        scripts.get_revision("0101").module.upgrade()
                connection.execute(
                    text("UPDATE alembic_version SET version_num = :revision"),
                    {"revision": legacy_revision},
                )
                key_oid, rollout_oid = connection.exec_driver_sql("""
                    SELECT to_regclass('platform.customer_api_key')::oid,
                           to_regclass('platform.customer_search_rollout')::oid
                """).one()

            with pytest.raises(RuntimeError, match="Original customer-workflows schema"):
                command.upgrade(config, "head")
            tag = "legacy-customer-workflows"
            with pytest.raises(RuntimeError, match="upgrade must reach head"):
                command.stamp(config, "head", tag=tag)
            with isolated.connect() as connection:
                assert MigrationContext.configure(connection).get_current_heads() == (
                    legacy_revision,
                )

            command.upgrade(config, "head", tag=tag)
            with isolated.connect() as connection:
                assert MigrationContext.configure(connection).get_current_heads() == (
                    SCHEMA_REVISION,
                )
                key, rollout, main = connection.exec_driver_sql("""
                    SELECT to_regclass('platform.customer_api_key')::oid,
                           to_regclass('platform.customer_search_rollout')::oid,
                           to_regclass('platform.protected_identifier_previous_function')::oid
                """).one()
                assert key == key_oid
                assert rollout is not None and (rollout_oid is None or rollout == rollout_oid)
                assert main is not None
        finally:
            isolated.dispose()
            admin.exec_driver_sql(f'DROP DATABASE "{database}" WITH (FORCE)')


def test_application_role_cannot_read_secret_hashes(customer_env):
    from sqlalchemy import create_engine

    from search_platform.configuration.settings import Settings

    engine = create_engine(Settings().database_url.get_secret_value())
    try:
        with engine.connect() as connection, pytest.raises(DBAPIError):
            connection.execute(text("SELECT secret_hash FROM platform.customer_api_key"))
    finally:
        engine.dispose()


def test_paid_key_search_is_billed_once_and_revocation_blocks_replay(customer_env, monkeypatch):
    import search_platform.search.api as search_api
    from search_platform.contracts.search import SearchResponse

    env = customer_env
    owner = env["register"]()
    charge(env, owner)
    key = make_key(env, owner)
    calls = []

    def successful(*args, **kwargs):
        calls.append(1)
        return SearchResponse(items=[])

    monkeypatch.setattr(search_api, "search", successful)
    bearer = {"Authorization": "Bearer " + key["secret"], "Idempotency-Key": "key-replay-0001"}
    first = env["client"].get("/v1/search?q=shoes", headers=bearer)
    repeat = env["client"].get("/v1/search?q=shoes", headers=bearer)
    assert first.status_code == repeat.status_code == 200
    assert repeat.headers["x-idempotent-replay"] == "true"
    assert len(calls) == 1 and balance(env, owner) == 968
    revoked = env["client"].post(f"/v1/api-keys/{key['key_id']}/revoke", headers=headers(owner))
    assert revoked.status_code == 200
    assert env["client"].get("/v1/search?q=shoes", headers=bearer).status_code == 401
    assert balance(env, owner) == 968


def test_catalog_write_and_read_keys_keep_source_and_tenant_boundaries(customer_env):
    from test_acceptance import body

    env = customer_env
    owner, other = env["register"](), env["register"]()
    key = make_key(env, owner, scopes=["catalog:read", "catalog:write"])
    bearer = {"Authorization": "Bearer " + key["secret"]}
    payload = body(source_id=owner["account"]["source_id"])
    created = env["client"].post("/v1/canonical/mutations", headers=bearer, json=payload)
    assert created.status_code == 202, created.text
    path = "/v1/canonical/entities/item/same-item"
    assert env["client"].get(path, headers=bearer).status_code == 200
    other_key = make_key(env, other, scopes=["catalog:read"])
    assert (
        env["client"]
        .get(path, headers={"Authorization": "Bearer " + other_key["secret"]})
        .status_code
        == 404
    )
    read_key = make_key(env, owner, scopes=["catalog:read"])
    assert (
        env["client"]
        .post(
            "/v1/canonical/mutations",
            json=payload,
            headers={"Authorization": "Bearer " + read_key["secret"]},
        )
        .status_code
        == 403
    )


def test_concurrent_creation_cannot_exceed_active_key_limit(customer_env):
    from concurrent.futures import ThreadPoolExecutor

    env = customer_env
    owner = env["register"]()
    for index in range(19):
        make_key(env, owner, name=f"Storefront {index}")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(
                lambda index: env["client"].post(
                    "/v1/api-keys", headers=headers(owner), json={"name": f"Concurrent {index}"}
                ),
                range(4),
            )
        )
    assert sorted(result.status_code for result in results) == [201, 409, 409, 409]
    listed = env["client"].get("/v1/api-keys", headers=headers(owner)).json()
    assert len(listed) == 20
    revoked = env["client"].post(
        f"/v1/api-keys/{listed[0]['key_id']}/revoke", headers=headers(owner)
    )
    assert revoked.status_code == 200
    make_key(env, owner)
