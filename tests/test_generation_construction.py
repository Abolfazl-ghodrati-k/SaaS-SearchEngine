import importlib.util
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from generation_test_support import activate_legacy_fixture
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_generation_planning import bootstrap_inputs, create_plan, legacy_inputs
from test_indexing import generation
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_projection import projection as projection

from search_platform.configuration import generation_construction
from search_platform.indexing.document import index_name
from search_platform.infrastructure.database import SCHEMA_REVISION
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

CONSTRUCTION_SCHEMA = (
    "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/"
    "generation-plans/{plan_id}/generation"
)


def construct(
    fixture,
    *,
    index=0,
    registry_id="catalog-default",
    activation_id="activation-1",
    plan_id="plan-1",
    body=None,
):
    return fixture["client"].post(
        f"/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/"
        f"generation-plans/{plan_id}/generation",
        json={} if body is None else body,
        headers={**headers(fixture, index), "Idempotency-Key": plan_id},
    )


def recover(
    fixture,
    *,
    index=0,
    registry_id="catalog-default",
    activation_id="activation-1",
    plan_id="plan-1",
):
    return fixture["client"].get(
        f"/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/"
        f"generation-plans/{plan_id}/generation",
        headers=headers(fixture, index),
    )


def prepared_plan(fixture, *, legacy=False):
    evidence = legacy_inputs(fixture) if legacy else bootstrap_inputs(fixture)
    response = create_plan(fixture)
    assert response.status_code == 201, response.text
    return evidence, response.json()


def test_constructs_exact_plan_bound_unexecuted_generation_and_recovers(indexing):
    _, plan = prepared_plan(indexing)
    created = construct(indexing)
    assert created.status_code == 201, created.text
    result = created.json()
    assert result["duplicate"] is False
    assert result["generation_plan_id"] == "plan-1"
    assert result["state"] == "creating"
    assert result["version"] == result["epoch"] == 1
    assert result["target_registry_revision"] == plan["target_revision"]
    assert result["target_registry_semantic_digest"] == plan["target_semantic_digest"]
    for field in (
        "registry_id",
        "activation_id",
        "compilation_id",
        "compiler_version",
        "artifact_schema_version",
        "compiled_semantic_digest",
        "planning_policy_version",
    ):
        assert result[field] == plan[field]
    assert result["planned_transition"] == plan["transition"]
    recovered = recover(indexing)
    assert recovered.status_code == 200
    assert recovered.json() == {key: value for key, value in result.items() if key != "duplicate"}


def test_exact_lost_response_style_retry_returns_same_generation(indexing):
    prepared_plan(indexing)
    first = construct(indexing)
    retry = construct(indexing)
    assert first.status_code == 201 and retry.status_code == 200
    assert retry.json()["duplicate"] is True
    assert retry.json()["generation_id"] == first.json()["generation_id"]
    assert retry.json()["created_at"] == first.json()["created_at"]
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_plan_id='plan-1'"""),
                {"tenant": indexing["tenants"][0]},
            ).scalar_one()
            == 1
        )


def test_concurrent_exact_construction_converges_to_one_generation(indexing):
    prepared_plan(indexing)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: construct(indexing), range(4)))
    assert sorted(response.status_code for response in responses) == [200, 200, 200, 201]
    bodies = [response.json() for response in responses]
    assert len({body["generation_id"] for body in bodies}) == 1
    assert sum(not body["duplicate"] for body in bodies) == 1


def test_transaction_rollback_after_insert_leaves_no_orphan_and_retry_recovers(indexing):
    prepared_plan(indexing)
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])

    def fail(stage):
        assert stage == "after_insert"
        raise RuntimeError("injected construction crash")

    with pytest.raises(RuntimeError, match="injected construction crash"):
        generation_construction.create(
            indexing["runtime"],
            claims,
            "catalog-default",
            "activation-1",
            "plan-1",
            "crash-request",
            checkpoint=fail,
        )
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.search_generation
                  WHERE tenant_id=:tenant AND generation_plan_id='plan-1'"""),
                {"tenant": indexing["tenants"][0]},
            ).scalar_one()
            == 0
        )
    retry = construct(indexing)
    assert retry.status_code == 201
    assert retry.json()["duplicate"] is False


def test_committed_plan_remains_consumable_after_serving_state_changes(indexing):
    prepared_plan(indexing)
    serving = generation(indexing, indexing["tenants"][0])
    activate_legacy_fixture(indexing["admin"], indexing["tenants"][0], serving)
    result = construct(indexing)
    assert result.status_code == 201, result.text
    assert result.json()["state"] == "creating"


def test_missing_foreign_or_wrong_path_is_non_disclosing(indexing):
    prepared_plan(indexing)
    assert recover(indexing, plan_id="missing").status_code == 404
    assert construct(indexing, plan_id="missing").status_code == 404
    assert recover(indexing, registry_id="wrong").status_code == 404
    assert construct(indexing, registry_id="wrong").status_code == 404
    assert recover(indexing, activation_id="wrong").status_code == 404
    assert construct(indexing, activation_id="wrong").status_code == 404
    assert recover(indexing, index=1).status_code == 404
    assert construct(indexing, index=1).status_code == 404


def test_corrupted_compilation_evidence_fails_closed(indexing):
    prepared_plan(indexing)
    tenant = indexing["tenants"][0]
    with indexing["admin"].connect() as connection:
        artifact = connection.execute(
            text("""SELECT compiled_artifact FROM platform.lexical_registry_compilation
              WHERE tenant_id=:tenant AND compilation_id='compilation-1'"""),
            {"tenant": tenant},
        ).scalar_one()
    try:
        with indexing["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.lexical_registry_compilation
                  SET compiled_artifact=compiled_artifact || '{"registry_fields":[]}'::jsonb
                  WHERE tenant_id=:tenant AND compilation_id='compilation-1'"""),
                {"tenant": tenant},
            )
        result = construct(indexing)
        assert result.status_code == 500
        assert result.json()["error"]["code"] == "COMPILED_ARTIFACT_INTEGRITY_FAILURE"
        with indexing["admin"].connect() as connection:
            assert (
                connection.execute(
                    text("""SELECT count(*) FROM platform.search_generation
                  WHERE tenant_id=:tenant AND generation_plan_id IS NOT NULL"""),
                    {"tenant": tenant},
                ).scalar_one()
                == 0
            )
    finally:
        with indexing["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.lexical_registry_compilation
                  SET compiled_artifact=CAST(:artifact AS jsonb)
                  WHERE tenant_id=:tenant AND compilation_id='compilation-1'"""),
                {"tenant": tenant, "artifact": json.dumps(artifact)},
            )


def _direct_values(indexing):
    tenant = indexing["tenants"][0]
    with indexing["admin"].connect() as connection:
        plan = dict(
            connection.execute(
                text("SELECT * FROM platform.generation_plan WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            )
            .mappings()
            .one()
        )
        bucket = connection.execute(
            text("SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:tenant"),
            {"tenant": tenant},
        ).scalar_one()
    identifier = uuid4()
    return {
        "placement_bucket": bucket,
        "tenant_id": tenant,
        "generation_id": identifier,
        "physical_index": index_name(identifier),
        "generation_plan_id": plan["plan_id"],
        "registry_id": plan["registry_id"],
        "activation_id": plan["activation_id"],
        "target_registry_revision": plan["target_revision"],
        "target_registry_semantic_digest": plan["target_semantic_digest"],
        "compilation_id": plan["compilation_id"],
        "compiler_version": plan["compiler_version"],
        "artifact_schema_version": plan["artifact_schema_version"],
        "compiled_semantic_digest": plan["compiled_semantic_digest"],
        "planning_policy_version": plan["planning_policy_version"],
        "planned_transition": plan["transition"],
        "construction_principal_id": "direct-test",
        "construction_source_id": "source",
        "construction_request_id": "direct-test",
    }


def _direct_insert(connection, values):
    columns = list(values)
    connection.execute(
        text(
            "INSERT INTO platform.search_generation ("
            + ",".join(columns)
            + ") VALUES ("
            + ",".join(":" + column for column in columns)
            + ")"
        ),
        values,
    )


@pytest.mark.parametrize(
    "column,value",
    [
        ("generation_plan_id", "wrong-plan"),
        ("registry_id", "wrong-registry"),
        ("activation_id", "wrong-activation"),
        ("target_registry_revision", 2),
        ("compilation_id", "wrong-compilation"),
        ("target_registry_semantic_digest", "sha256:" + "0" * 64),
        ("compiler_version", "wrong"),
        ("artifact_schema_version", "wrong"),
        ("planned_transition", "wrong"),
    ],
)
def test_direct_sql_rejects_inconsistent_provenance(indexing, column, value):
    prepared_plan(indexing)
    values = _direct_values(indexing)
    values[column] = value
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        _direct_insert(connection, values)


def test_direct_sql_rejects_wrong_tenant_and_second_generation(indexing):
    prepared_plan(indexing)
    values = _direct_values(indexing)
    foreign = dict(values)
    foreign["tenant_id"] = indexing["tenants"][1]
    with indexing["admin"].connect() as connection:
        foreign["placement_bucket"] = connection.execute(
            text("SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:tenant"),
            {"tenant": indexing["tenants"][1]},
        ).scalar_one()
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        _direct_insert(connection, foreign)

    created = construct(indexing)
    assert created.status_code == 201
    second = _direct_values(indexing)
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        _direct_insert(connection, second)


def test_construction_has_no_execution_or_serving_side_effects(indexing):
    active_generation, _ = legacy_inputs(indexing)
    assert create_plan(indexing).status_code == 201
    tenant = indexing["tenants"][0]

    def counts():
        with indexing["admin"].connect() as connection:
            return {
                table: connection.execute(
                    text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"),
                    {"tenant": tenant},
                ).scalar_one()
                for table in (
                    "generation_rebuild",
                    "generation_catchup",
                    "generation_validation",
                    "index_work",
                    "visibility_work",
                    "generation_activation",
                )
            }

    def indices():
        return sorted(
            (entry["index"], entry["uuid"])
            for entry in indexing["adapter"]
            .request("GET", "/_cat/indices", params={"format": "json"})
            .json()
        )

    before_counts = counts()
    before_indices = indices()
    search_before = indexing["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(indexing)
    )
    with indexing["admin"].connect() as connection:
        before_serving = connection.execute(
            text("""SELECT generation_id,version,epoch,activated_at FROM platform.search_generation
              WHERE tenant_id=:tenant AND state='active'"""),
            {"tenant": tenant},
        ).one()
    assert before_serving.generation_id == active_generation
    assert construct(indexing).status_code == 201
    assert counts() == before_counts
    assert indices() == before_indices
    search_after = indexing["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(indexing)
    )
    assert search_after.status_code == search_before.status_code == 200
    assert search_after.json() == search_before.json()
    with indexing["admin"].connect() as connection:
        after_serving = connection.execute(
            text("""SELECT generation_id,version,epoch,activated_at FROM platform.search_generation
              WHERE tenant_id=:tenant AND state='active'"""),
            {"tenant": tenant},
        ).one()
    assert after_serving == before_serving


def test_legacy_generations_remain_valid_and_unbound(indexing):
    identifier = generation(indexing, indexing["tenants"][0])
    with indexing["admin"].connect() as connection:
        row = connection.execute(
            text("""SELECT generation_plan_id,compilation_id,construction_request_id
              FROM platform.search_generation WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": identifier},
        ).one()
    assert row == (None, None, None)


def test_construction_does_not_require_an_opensearch_fixture(projection):
    bootstrap_inputs(projection)
    assert create_plan(projection).status_code == 201
    result = construct(projection)
    assert result.status_code == 201, result.text
    assert recover(projection).json()["generation_id"] == result.json()["generation_id"]


def test_rls_runtime_role_and_closed_openapi_contract(indexing):
    prepared_plan(indexing)
    assert construct(indexing).status_code == 201
    assert construct(indexing, body={"compilation_id": "forbidden"}).status_code == 400
    actual = (
        "/v1/lexical-registries/catalog-default/activation-intents/activation-1/"
        "generation-plans/plan-1/generation"
    )
    assert indexing["client"].post(actual, json={}).status_code == 401
    assert indexing["client"].get(actual).status_code == 401
    mismatch = indexing["client"].post(
        actual,
        json={},
        headers={**headers(indexing), "Idempotency-Key": "different"},
    )
    assert mismatch.status_code == 400
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    with authenticated_transaction(indexing["runtime"], claims) as (connection, _):
        assert (
            connection.execute(text("SELECT count(*) FROM platform.search_generation")).scalar_one()
            == 1
        )
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.search_generation
              WHERE tenant_id=:foreign"""),
                {"foreign": indexing["tenants"][1]},
            ).scalar_one()
            == 0
        )
    with indexing["admin"].connect() as connection:
        flags = connection.execute(
            text("""SELECT relrowsecurity,relforcerowsecurity FROM pg_class
              WHERE oid='platform.search_generation'::regclass""")
        ).one()
        assert all(flags)
        assert (
            connection.execute(
                text(
                    "SELECT has_table_privilege('search_app','platform.search_generation','INSERT')"
                )
            ).scalar_one()
            is False
        )
        assert (
            connection.execute(
                text("""SELECT has_column_privilege('search_app','platform.search_generation',
              'generation_plan_id','INSERT')""")
            ).scalar_one()
            is True
        )

    schema = indexing["client"].get("/openapi.json").json()
    operation = schema["paths"][CONSTRUCTION_SCHEMA]["post"]
    assert {"200", "201", "400", "401", "404"} <= operation["responses"].keys()
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/GenerationConstructionRequest"
    }
    for name in (
        "GenerationConstructionRequest",
        "GenerationConstructionResponse",
        "GenerationConstructionCreationResponse",
    ):
        assert schema["components"]["schemas"][name]["additionalProperties"] is False


def test_construction_migration_history_guard_in_rollback_transaction(indexing):
    prepared_plan(indexing)
    assert construct(indexing).status_code == 201
    spec = importlib.util.spec_from_file_location(
        "construction_migration",
        Path(__file__).resolve().parents[1] / "migrations/versions/0030_generation_construction.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain durable generation construction"):
                    migration.downgrade()
        finally:
            transaction.rollback()
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == SCHEMA_REVISION
        )
