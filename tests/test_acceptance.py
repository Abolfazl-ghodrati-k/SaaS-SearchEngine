import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from search_platform.canonical_acceptance.service import accept_item
from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import ItemCreate
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.main import app
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

TABLES = ("outbox", "mutation_journal", "mutation_receipt", "canonical_item")
CLEANUP_TABLES = (
    "automatic_index_setup",
    "generation_rebuild_item",
    "generation_rebuild",
    "generation_index_construction",
    "generation_plan",
    "serving_compatibility_analysis",
    "serving_baseline",
    "contextual_facet_policy_head",
    "contextual_facet_policy_revision",
    "lexical_registry_compilation",
    "lexical_registry_compatibility_analysis",
    "lexical_registry_activation_intent",
    "lexical_registry_head",
    "lexical_registry_revision",
    "outbox",
    "mutation_journal",
    "mutation_receipt",
    "publication_journal",
    "publication_item",
    "publication",
    "canonical_item",
)


def body(**changes):
    value = {
        "schema_version": "1.0",
        "event_id": "same-event",
        "source_id": "source",
        "entity": {"type": "item", "id": "same-item"},
        "domain": "metadata",
        "operation": "create",
        "authority_generation": 1,
        "scope_epoch": 1,
        "ordering": {
            "mode": "platform_cas",
            "expected_head_revision": 0,
            "expected_domain_revision": 0,
        },
        "payload": {"title": "A canonical item"},
        "observed_at": "2026-09-13T00:00:00Z",
    }
    value.update(changes)
    return value


@pytest.fixture
def setup():
    settings = Settings()
    tenants = [f"acceptance-{uuid4()}" for _ in range(2)]
    with ExitStack() as resources:
        admin = create_engine(os.environ["TEST_ADMIN_URL"])
        resources.callback(admin.dispose)
        runtime = build_engine(settings)
        resources.callback(runtime.dispose)
        resources.callback(cleanup_tenants, admin, tenants)
        tokens = []
        for tenant in tenants:
            principal, version = provision(admin, tenant, "source")
            tokens.append(issue_token(settings, tenant, "source", principal, version))
        principal, version = provision(admin, tenants[0], "other", own_items=False)
        other = issue_token(settings, tenants[0], "other", principal, version)
        with TestClient(app) as client:
            yield {
                "admin": admin,
                "runtime": runtime,
                "settings": settings,
                "tenants": tenants,
                "tokens": tokens,
                "other": other,
                "client": client,
            }


def cleanup_tenants(admin, tenants):
    with admin.begin() as connection:
        for private_table in ("indexed_search_session", "search_request_lease"):
            connection.execute(
                text(f"DELETE FROM platform.{private_table} WHERE tenant_id IN (:a,:b)"),
                {"a": tenants[0], "b": tenants[1]},
            )
        connection.execute(
            text("""DELETE FROM platform.generation_rebuild_item
              WHERE tenant_id IN (:a,:b)"""),
            {"a": tenants[0], "b": tenants[1]},
        )
        connection.execute(
            text("""DELETE FROM platform.generation_rebuild
              WHERE tenant_id IN (:a,:b)"""),
            {"a": tenants[0], "b": tenants[1]},
        )
        connection.execute(
            text("""DELETE FROM platform.generation_index_construction
              WHERE tenant_id IN (:a,:b)"""),
            {"a": tenants[0], "b": tenants[1]},
        )
        connection.execute(
            text("""DELETE FROM platform.generation_transition t
              USING platform.search_generation g
              WHERE (t.placement_bucket,t.tenant_id,t.generation_id)=
                (g.placement_bucket,g.tenant_id,g.generation_id)
                AND g.tenant_id IN (:a,:b) AND g.generation_plan_id IS NOT NULL"""),
            {"a": tenants[0], "b": tenants[1]},
        )
        connection.execute(
            text("""DELETE FROM platform.search_generation
              WHERE tenant_id IN (:a,:b) AND generation_plan_id IS NOT NULL"""),
            {"a": tenants[0], "b": tenants[1]},
        )
        for table in (*CLEANUP_TABLES, "ownership_scope", "source_registration", "tenant"):
            connection.execute(
                text(f"DELETE FROM platform.{table} WHERE tenant_id IN (:a,:b)"),
                {"a": tenants[0], "b": tenants[1]},
            )


def post(setup, value=None, token=None, **kwargs):
    return setup["client"].post(
        "/v1/canonical/mutations",
        json=body() if value is None else value,
        headers={"Authorization": f"Bearer {token or setup['tokens'][0]}"},
        **kwargs,
    )


def counts(setup):
    with setup["admin"].connect() as connection:
        return [
            connection.execute(
                text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"),
                {"tenant": setup["tenants"][0]},
            ).scalar_one()
            for table in TABLES
        ]


def test_success_and_receipt(setup):
    response = post(setup)
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["status"] == "accepted" and accepted["duplicate"] is False
    assert counts(setup) == [1, 1, 1, 1]
    with setup["admin"].connect() as connection:
        state = (
            connection.execute(
                text("SELECT * FROM platform.canonical_item WHERE tenant_id=:tenant"),
                {"tenant": setup["tenants"][0]},
            )
            .mappings()
            .one()
        )
        assert state["lifecycle"] == "unpublished"
        assert state["head_revision"] == state["domain_revision"] == 1
        assert state["metadata"] == body()["payload"]
        assert (
            connection.execute(
                text(
                    "SELECT mutation_revision FROM platform.ownership_scope WHERE tenant_id=:tenant"
                ),
                {"tenant": setup["tenants"][0]},
            ).scalar_one()
            == 1
        )
    result = setup["client"].get(
        accepted["progress_url"], headers={"Authorization": f"Bearer {setup['tokens'][0]}"}
    )
    assert result.status_code == 200
    assert result.json()["projection"]["status"] == result.json()["indexing"]["status"] == "pending"


def test_exact_retry_and_normalization_before_current_fences(setup):
    first = post(setup, body(payload={"title": "Caf\u00e9"})).json()
    with setup["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.ownership_scope SET scope_epoch=2, authority_generation=2 WHERE tenant_id=:tenant"
            ),
            {"tenant": setup["tenants"][0]},
        )
    retry = post(
        setup,
        body(
            payload={"title": "Cafe\u0301"},
            trace={"connector_run_id": "new-trace"},
            tenant_id=setup["tenants"][0],
            observed_at="2026-09-13T03:30:00+03:30",
        ),
    )
    assert retry.status_code == 200, retry.text
    assert retry.json() == {**first, "duplicate": True}
    assert counts(setup) == [1, 1, 1, 1]


def test_conflicting_duplicate(setup):
    original = post(setup).json()
    conflict = post(setup, body(payload={"title": "Changed"}))
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert conflict.json()["error"]["receipt_id"] == original["receipt_id"]
    assert counts(setup) == [1, 1, 1, 1]


def test_concurrent_duplicate_delivery(setup):
    claims = verify_bearer(f"Bearer {setup['tokens'][0]}", setup["settings"])
    mutation = ItemCreate.model_validate(body())
    with ThreadPoolExecutor(max_workers=5) as executor:
        results = list(
            executor.map(
                lambda _: accept_item(setup["runtime"], claims, mutation, str(uuid4())), range(5)
            )
        )
    assert len({r.receipt_id for r in results}) == 1
    assert sum(not r.duplicate for r in results) == 1
    assert counts(setup) == [1, 1, 1, 1]


def test_same_item_different_events_conflict(setup):
    assert post(setup).status_code == 202
    assert (
        post(setup, body(event_id="different-event")).json()["error"]["code"] == "REVISION_CONFLICT"
    )
    assert counts(setup) == [1, 1, 1, 1]


@pytest.mark.parametrize("stage", ["canonical", "receipt", "journal", "before_commit"])
def test_rollback_at_each_boundary(setup, stage):
    claims = verify_bearer(f"Bearer {setup['tokens'][0]}", setup["settings"])

    def fail(current):
        # A second connection must not see staged writes before commit.
        assert counts(setup) == [0, 0, 0, 0]
        if current == stage:
            raise RuntimeError("injected pre-commit failure")

    with pytest.raises(RuntimeError, match="injected"):
        accept_item(
            setup["runtime"],
            claims,
            ItemCreate.model_validate(body()),
            "rollback-test",
            checkpoint=fail,
        )
    assert counts(setup) == [0, 0, 0, 0]
    with setup["admin"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT mutation_revision FROM platform.ownership_scope WHERE tenant_id=:tenant"
                ),
                {"tenant": setup["tenants"][0]},
            ).scalar_one()
            == 0
        )
    assert post(setup).status_code == 202


def test_tenant_and_source_isolation(setup):
    a = post(setup).json()
    b = post(setup, token=setup["tokens"][1]).json()
    assert a["receipt_id"] != b["receipt_id"]
    assert post(setup, body(tenant_id=setup["tenants"][1])).status_code == 403
    assert post(setup, body(source_id="other")).status_code == 403
    assert post(setup, body(source_id="other"), token=setup["other"]).status_code == 403
    for token in (setup["tokens"][1], setup["other"]):
        response = setup["client"].get(
            a["progress_url"], headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 404
    claims = verify_bearer(f"Bearer {setup['tokens'][0]}", setup["settings"])
    with authenticated_transaction(setup["runtime"], claims) as (connection, _):
        for table in TABLES:
            rows = (
                connection.execute(text(f"SELECT DISTINCT tenant_id FROM platform.{table}"))
                .scalars()
                .all()
            )
            assert rows == [setup["tenants"][0]]
    # RLS rejects an INSERT explicitly targeting B even with A's verified transaction.
    with pytest.raises(DBAPIError) as failure:
        with authenticated_transaction(setup["runtime"], claims) as (connection, _):
            connection.execute(
                text("""INSERT INTO platform.canonical_item
                (placement_bucket,tenant_id,source_id,item_id,incarnation,head_revision,domain_revision,
                 metadata,scope_id,authority_generation,scope_epoch,created_at)
                VALUES (0,:b,'source','intrusion',:inc,1,1,'{}','items',1,1,now())"""),
                {"b": setup["tenants"][1], "inc": uuid4()},
            )
    assert failure.value.orig.sqlstate == "42501"
    with pytest.raises(DBAPIError) as failure:
        with authenticated_transaction(setup["runtime"], claims) as (connection, _):
            connection.execute(
                text("UPDATE platform.canonical_item SET head_revision=99 WHERE tenant_id=:b"),
                {"b": setup["tenants"][1]},
            )
    assert failure.value.orig.sqlstate == "42501"
    with setup["runtime"].connect() as connection:
        for table in TABLES:
            assert (
                connection.execute(text(f"SELECT count(*) FROM platform.{table}")).scalar_one() == 0
            )


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"authority_generation": 2}, "AUTHORIZATION_FAILED"),
        ({"scope_epoch": 2}, "SCOPE_FENCE_CONFLICT"),
        (
            {
                "ordering": {
                    "mode": "platform_cas",
                    "expected_head_revision": 1,
                    "expected_domain_revision": 0,
                }
            },
            "REVISION_CONFLICT",
        ),
        ({"operation": "replace"}, "SCHEMA_VALIDATION_FAILED"),
        ({"payload": {"title": "valid", "price": 123}}, "SCHEMA_VALIDATION_FAILED"),
    ],
)
def test_guards_and_unsupported_fields(setup, changes, code):
    response = post(setup, body(**changes))
    assert response.json()["error"]["code"] == code
    assert counts(setup) == [0, 0, 0, 0]


@pytest.mark.parametrize(
    "mode", ["missing", "forged", "expired", "audience", "revoked", "principal"]
)
def test_authentication_failures(setup, mode):
    token = setup["tokens"][0]
    if mode == "missing":
        response = setup["client"].post("/v1/canonical/mutations", json=body())
    else:
        data = jwt.decode(token, options={"verify_signature": False})
        if mode == "expired":
            data.update(iat=1, nbf=1, exp=900)
        if mode == "audience":
            data["aud"] = "another-service"
        if mode == "principal":
            data["sub"] = "wrong-principal"
        if mode == "revoked":
            with setup["admin"].begin() as connection:
                connection.execute(
                    text(
                        "UPDATE platform.source_registration SET credential_version=2 WHERE tenant_id=:tenant"
                    ),
                    {"tenant": setup["tenants"][0]},
                )
        token = jwt.encode(
            data,
            "wrong-signing-key-with-at-least-32-characters"
            if mode == "forged"
            else setup["settings"].auth_signing_key.get_secret_value(),
            algorithm="HS256",
        )
        response = post(setup, token=token)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTHENTICATION_FAILED"
    assert counts(setup) == [0, 0, 0, 0]


def test_transport_and_idempotency_header_bounds(setup):
    headers = {"Authorization": f"Bearer {setup['tokens'][0]}", "Content-Type": "application/json"}
    large = setup["client"].post(
        "/v1/canonical/mutations", content=json.dumps(body()) + " " * 16384, headers=headers
    )
    assert large.status_code == 413
    invalid = setup["client"].post("/v1/canonical/mutations", content="{", headers=headers)
    assert invalid.status_code == 400
    headers["Idempotency-Key"] = "different-identity"
    conflict = setup["client"].post("/v1/canonical/mutations", json=body(), headers=headers)
    assert conflict.status_code == 400
    assert counts(setup) == [0, 0, 0, 0]


def test_partition_mapping_and_immutable_evidence(setup):
    assert post(setup).status_code == 202
    claims = verify_bearer(f"Bearer {setup['tokens'][0]}", setup["settings"])
    for table in ("mutation_receipt", "mutation_journal", "outbox"):
        with pytest.raises(DBAPIError):
            with authenticated_transaction(setup["runtime"], claims) as (connection, _):
                connection.execute(text(f"DELETE FROM platform.{table}"))
    with pytest.raises(DBAPIError) as failure:
        with authenticated_transaction(setup["runtime"], claims) as (connection, _):
            connection.execute(
                text("""INSERT INTO platform.canonical_item
                (placement_bucket,tenant_id,source_id,item_id,incarnation,head_revision,domain_revision,
                 metadata,scope_id,authority_generation,scope_epoch,created_at)
                VALUES (1,:tenant,'source','new-item',:inc,1,1,'{}','items',1,1,now())"""),
                {"tenant": setup["tenants"][0], "inc": uuid4()},
            )
    assert failure.value.orig.sqlstate == "23503"


def test_database_commit_failure_returns_no_acceptance(setup):
    # PostgreSQL executes this constraint trigger at COMMIT, after all four writes.
    # This exercises real database failure, not a mocked transaction/driver.
    function = "reject_commit_" + uuid4().hex
    tenant = setup["tenants"][0]  # Generated UUID fixture, never arbitrary SQL input.
    with setup["admin"].begin() as connection:
        connection.exec_driver_sql(f"""CREATE FUNCTION platform.{function}() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
                IF NEW.tenant_id = '{tenant}' THEN
                    RAISE EXCEPTION 'test commit failure' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END $$""")
        for partition in range(4):
            connection.exec_driver_sql(f"""CREATE CONSTRAINT TRIGGER {function}
                AFTER INSERT ON platform.outbox_b{partition} DEFERRABLE INITIALLY DEFERRED
                FOR EACH ROW EXECUTE FUNCTION platform.{function}()""")
    try:
        response = post(setup)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "DURABILITY_UNAVAILABLE"
        assert counts(setup) == [0, 0, 0, 0]
        assert "test commit failure" not in response.text
    finally:
        with setup["admin"].begin() as connection:
            for partition in range(4):
                connection.exec_driver_sql(
                    f"DROP TRIGGER {function} ON platform.outbox_b{partition}"
                )
            connection.exec_driver_sql(f"DROP FUNCTION platform.{function}()")
    assert post(setup).status_code == 202
