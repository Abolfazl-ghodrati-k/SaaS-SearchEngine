import importlib.util
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from generation_test_support import activate_legacy_fixture
from generation_test_support import withdraw_and_retire_legacy_fixture as retire
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_indexing import generation
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_lexical_registry_compatibility import analyze
from test_projection import projection as projection
from test_serving_baseline import (
    active,
    baseline_request,
    capture,
    inputs,
    serving_analysis,
)

from search_platform.configuration import generation_planning
from search_platform.contracts.generation_planning import GenerationPlanRequest
from search_platform.infrastructure.database import SCHEMA_REVISION
from search_platform.tenancy.authentication import verify_bearer

PLANS = "/v1/lexical-registries/catalog-default/activation-intents/activation-1/generation-plans"
PLANS_SCHEMA = (
    "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/generation-plans"
)


def create_plan(
    fixture,
    plan_id="plan-1",
    analysis_id="serving-analysis-1",
    index=0,
    registry_id="catalog-default",
    activation_id="activation-1",
    **extra,
):
    body = {
        "plan_id": plan_id,
        "compatibility_analysis_id": analysis_id,
        **extra,
    }
    return fixture["client"].post(
        f"/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/generation-plans",
        json=body,
        headers={**headers(fixture, index), "Idempotency-Key": plan_id},
    )


def read_plan(
    fixture,
    plan_id="plan-1",
    index=0,
    registry_id="catalog-default",
    activation_id="activation-1",
):
    return fixture["client"].get(
        f"/v1/lexical-registries/{registry_id}/activation-intents/"
        f"{activation_id}/generation-plans/{plan_id}",
        headers=headers(fixture, index),
    )


def bootstrap_inputs(fixture, index=0):
    inputs(fixture, index=index)
    result = serving_analysis(fixture, baseline_id=None, index=index)
    assert result.status_code == 201, result.text
    return result.json()


def legacy_inputs(fixture, index=0):
    identifier = active(fixture, index=index)
    assert (
        capture(
            fixture,
            baseline_request(fixture, identifier, index=index),
            index=index,
        ).status_code
        == 201
    )
    inputs(fixture, index=index)
    result = serving_analysis(fixture, index=index)
    assert result.status_code == 201, result.text
    return identifier, result.json()


def test_bootstrap_plan_is_immutable_semantic_decision_and_recovers(indexing):
    analysis = bootstrap_inputs(indexing)
    response = create_plan(indexing)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["duplicate"] is False
    assert result["baseline_kind"] == "bootstrap"
    assert result["baseline_id"] is result["baseline_semantic_digest"] is None
    assert result["serving_history_count"] == 0
    assert result["serving_fence"] == analysis["serving_fence"]
    assert result["compatibility_classification"] == "initial_configuration"
    assert result["policy_reason"] == "no_serving_generation"
    assert result["planning_policy_version"] == "generation-planning/1.0"
    assert result["transition"] == "construct_generation"
    assert result["target_revision"] == analysis["target_revision"]
    assert result["compiled_semantic_digest"] == analysis["compiled_semantic_digest"]
    recovered = read_plan(indexing)
    assert recovered.status_code == 200
    assert recovered.json() == {key: value for key, value in result.items() if key != "duplicate"}


def test_legacy_runtime_plan_requires_construction_and_preserves_exact_baseline(indexing):
    identifier, analysis = legacy_inputs(indexing)
    result = create_plan(indexing).json()
    assert result["baseline_kind"] == "legacy_fixed_runtime"
    assert result["baseline_id"] == "baseline-1"
    assert result["baseline_semantic_digest"] == analysis["baseline_semantic_digest"]
    assert result["serving_history_count"] is None
    assert result["compatibility_classification"] == "rebuild_required"
    assert result["policy_reason"] == "legacy_requires_reconstruction"
    assert result["transition"] == "construct_generation"
    assert "generation_id" not in result
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.search_generation
                  WHERE tenant_id=:tenant AND generation_id<>:identifier"""),
                {"tenant": indexing["tenants"][0], "identifier": identifier},
            ).scalar_one()
            == 0
        )


def test_exact_retry_conflict_and_historical_recovery(indexing):
    identifier, _ = legacy_inputs(indexing)
    first = create_plan(indexing)
    retry = create_plan(indexing)
    conflict = create_plan(indexing, analysis_id="different")
    assert first.status_code == 201 and retry.status_code == 200
    assert retry.json()["duplicate"] is True
    assert retry.json()["created_at"] == first.json()["created_at"]
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    retire(indexing["admin"], indexing["tenants"][0], identifier)
    assert read_plan(indexing).status_code == 200
    stale_retry = create_plan(indexing)
    assert stale_retry.status_code == 200 and stale_retry.json()["duplicate"] is True


def test_concurrent_exact_creation_converges_to_one_plan(indexing):
    bootstrap_inputs(indexing)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: create_plan(indexing), range(4)))
    assert sorted(response.status_code for response in responses) == [200, 200, 200, 201]
    assert sum(not response.json()["duplicate"] for response in responses) == 1
    assert len({response.json()["created_at"] for response in responses}) == 1
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.generation_plan WHERE tenant_id=:tenant"),
                {"tenant": indexing["tenants"][0]},
            ).scalar_one()
            == 1
        )


def test_only_serving_aware_analysis_is_accepted(indexing):
    inputs(indexing)
    registry_only = analyze(indexing)
    assert registry_only.status_code == 201
    assert registry_only.json()["planning_eligible"] is False
    result = create_plan(indexing, analysis_id="analysis-1")
    assert result.status_code == 404
    assert result.json()["error"]["code"] == "COMPATIBILITY_ANALYSIS_NOT_FOUND"


def test_route_activation_registry_and_analysis_must_match(indexing):
    bootstrap_inputs(indexing)
    assert create_plan(indexing, registry_id="wrong").status_code == 404
    assert create_plan(indexing, activation_id="wrong").status_code == 404
    assert create_plan(indexing, analysis_id="missing").status_code == 404
    assert read_plan(indexing, registry_id="wrong").status_code == 404
    assert read_plan(indexing, activation_id="wrong").status_code == 404


def test_corrupted_compilation_integrity_blocks_planning(indexing):
    bootstrap_inputs(indexing)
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
        result = create_plan(indexing)
        assert result.status_code == 500
        assert result.json()["error"]["code"] == "COMPILED_ARTIFACT_INTEGRITY_FAILURE"
    finally:
        with indexing["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.lexical_registry_compilation
                  SET compiled_artifact=CAST(:artifact AS jsonb)
                  WHERE tenant_id=:tenant AND compilation_id='compilation-1'"""),
                {"tenant": tenant, "artifact": json.dumps(artifact)},
            )


def test_stale_legacy_analysis_cannot_create_new_plan(indexing):
    identifier, _ = legacy_inputs(indexing)
    retire(indexing["admin"], indexing["tenants"][0], identifier)
    result = create_plan(indexing)
    assert result.status_code == 409
    assert result.json()["error"]["code"] == "STALE_SERVING_COMPATIBILITY"


def test_replacement_generation_invalidates_analysis_before_planning(indexing):
    legacy_inputs(indexing)
    active(indexing)
    result = create_plan(indexing)
    assert result.status_code == 409
    assert result.json()["error"]["code"] == "STALE_SERVING_COMPATIBILITY"


def test_bootstrap_becoming_serving_and_aba_never_revalidates_old_analysis(indexing):
    original = bootstrap_inputs(indexing)
    identifier = active(indexing)
    assert create_plan(indexing).status_code == 409
    retire(indexing["admin"], indexing["tenants"][0], identifier)
    assert create_plan(indexing).status_code == 409
    replacement = serving_analysis(indexing, baseline_id=None, analysis_id="after-aba")
    assert replacement.status_code == 201
    assert replacement.json()["serving_fence"] != original["serving_fence"]
    assert create_plan(indexing, plan_id="new-plan", analysis_id="after-aba").status_code == 201


def test_plan_creation_serializes_with_generation_activation(indexing):
    identifier, _ = legacy_inputs(indexing)
    replacement = generation(indexing, indexing["tenants"][0])
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    reached, release = Event(), Event()

    def pause(stage):
        assert stage == "before_insert"
        reached.set()
        assert release.wait(10)

    request = GenerationPlanRequest(
        plan_id="race-plan", compatibility_analysis_id="serving-analysis-1"
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        planning = pool.submit(
            generation_planning.create,
            indexing["runtime"],
            claims,
            "catalog-default",
            "activation-1",
            request,
            "race-request",
            checkpoint=pause,
        )
        try:
            assert reached.wait(10)
            with indexing["admin"].begin() as connection:
                assert (
                    connection.execute(
                        text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key,0))"),
                        {"key": "index-generation:" + indexing["tenants"][0]},
                    ).scalar_one()
                    is False
                )
            activating = pool.submit(
                activate_legacy_fixture,
                indexing["admin"],
                indexing["tenants"][0],
                replacement,
            )
        finally:
            release.set()
        assert planning.result().duplicate is False
        activating.result()
    assert read_plan(indexing, "race-plan").status_code == 200
    assert create_plan(indexing, "stale-plan").status_code == 409
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT state FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": identifier},
        ).scalar_one() in ("retired", "retained")


def test_tenant_isolation_rls_grants_and_non_disclosing_recovery(indexing):
    bootstrap_inputs(indexing)
    assert create_plan(indexing).status_code == 201
    assert read_plan(indexing, index=1).status_code == 404
    assert create_plan(indexing, index=1).status_code == 404
    with indexing["admin"].connect() as connection:
        flags = connection.execute(
            text("""SELECT relrowsecurity,relforcerowsecurity FROM pg_class
              WHERE oid='platform.generation_plan'::regclass""")
        ).one()
        assert all(flags)
        for privilege, expected in (
            ("SELECT", True),
            ("INSERT", True),
            ("UPDATE", False),
            ("DELETE", False),
        ):
            assert (
                connection.execute(
                    text("SELECT has_table_privilege('search_app','platform.generation_plan',:p)"),
                    {"p": privilege},
                ).scalar_one()
                is expected
            )


@pytest.mark.parametrize(
    "column,value",
    [
        ("target_semantic_digest", "sha256:" + "0" * 64),
        ("compilation_id", "missing"),
        ("target_revision", 2),
        ("baseline_id", "fabricated"),
        ("serving_fence", "sha256:" + "0" * 64),
    ],
)
def test_direct_sql_cannot_persist_incoherent_plan(indexing, column, value):
    legacy_inputs(indexing)
    assert create_plan(indexing).status_code == 201
    with indexing["admin"].connect() as connection:
        original = dict(
            connection.execute(
                text("SELECT * FROM platform.generation_plan WHERE tenant_id=:tenant"),
                {"tenant": indexing["tenants"][0]},
            )
            .mappings()
            .one()
        )
        columns = list(original)
    original["plan_id"] = "forged-" + column
    original[column] = value
    names = ",".join(columns)
    values = ",".join(":" + name for name in columns)
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        connection.execute(
            text(f"INSERT INTO platform.generation_plan ({names}) VALUES ({values})"), original
        )


def test_plan_creation_has_no_execution_or_search_side_effects(indexing):
    legacy_inputs(indexing)
    tenant = indexing["tenants"][0]

    def snapshot():
        with indexing["admin"].connect() as connection:
            tables = (
                connection.execute(
                    text("""SELECT table_name FROM information_schema.columns
              WHERE table_schema='platform' AND column_name='tenant_id'
                AND table_name<>'generation_plan' ORDER BY table_name""")
                )
                .scalars()
                .all()
            )
            return {
                table: sorted(
                    json.dumps(row[0], sort_keys=True, default=str)
                    for row in connection.execute(
                        text(
                            f'SELECT row_to_json(t) FROM platform."{table}" t '
                            "WHERE tenant_id=:tenant"
                        ),
                        {"tenant": tenant},
                    )
                )
                for table in tables
            }

    def indices():
        return sorted(
            (entry["index"], entry["uuid"])
            for entry in indexing["adapter"]
            .request("GET", "/_cat/indices", params={"format": "json"})
            .json()
        )

    search_before = indexing["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(indexing)
    )
    # The baseline probe legitimately consumes a durable search-budget token.
    # Freeze the inventory after that probe to isolate the plan's side effects.
    before = snapshot()
    before_indices = indices()
    assert create_plan(indexing).status_code == 201
    assert snapshot() == before
    assert indices() == before_indices
    search_after = indexing["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(indexing)
    )
    assert search_after.status_code == search_before.status_code == 200
    assert search_after.json() == search_before.json()


def test_closed_api_authentication_key_binding_and_openapi(indexing):
    body = {"plan_id": "plan-1", "compatibility_analysis_id": "analysis-1"}
    assert indexing["client"].post(PLANS, json=body).status_code == 401
    assert indexing["client"].get(PLANS + "/plan-1").status_code == 401
    assert create_plan(indexing, extra="forbidden").status_code == 400
    assert (
        indexing["client"]
        .post(
            PLANS,
            json=body,
            headers={**headers(indexing), "Idempotency-Key": "different"},
        )
        .status_code
        == 400
    )
    schema = indexing["client"].get("/openapi.json").json()
    operation = schema["paths"][PLANS_SCHEMA]["post"]
    assert {"200", "201", "400", "401", "404", "409"} <= operation["responses"].keys()
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/GenerationPlanRequest"
    }
    for name in (
        "GenerationPlanRequest",
        "GenerationPlanResponse",
        "GenerationPlanCreationResponse",
    ):
        assert schema["components"]["schemas"][name]["additionalProperties"] is False


def test_generation_plan_migration_history_guard_in_rollback_transaction(indexing):
    bootstrap_inputs(indexing)
    assert create_plan(indexing).status_code == 201
    spec = importlib.util.spec_from_file_location(
        "planning_migration",
        Path(__file__).resolve().parents[1] / "migrations/versions/0029_generation_planning.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain generation plan history"):
                    migration.downgrade()
        finally:
            transaction.rollback()
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == SCHEMA_REVISION
        )
