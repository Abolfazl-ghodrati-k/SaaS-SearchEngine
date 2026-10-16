import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_compiled_index_construction import request_index
from test_compiled_index_construction import take as take_index
from test_generation_construction import construct
from test_generation_planning import create_plan, legacy_inputs
from test_indexing import delete_fixture_indexes
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_mutation_lifecycle import mutation
from test_plan_generation_catchup import finish_catchup, mutate_and_project, request_catchup
from test_plan_generation_rebuild import make_rebuild_due, request_rebuild, take_rebuild
from test_plan_generation_validation import (
    finish_validation,
    ready_generation,
    request_validation,
    step_validation,
)
from test_projection import projection as projection

from search_platform.configuration import compiled_index_construction
from search_platform.indexing import plan_activation, rebuild
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.projection.store import LeaseLost

ACTIVATION = (
    "/v1/lexical-registries/catalog-default/activation-intents/activation-1/"
    "generation-plans/plan-1/generation/activation"
)
ACTIVATION_SCHEMA = (
    "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/"
    "generation-plans/{plan_id}/generation/activation"
)


def request_activation(fixture, *, index=0, body=None):
    return fixture["client"].post(
        ACTIVATION,
        json={} if body is None else body,
        headers={**headers(fixture, index), "Idempotency-Key": "plan-1"},
    )


def get_activation(fixture, *, index=0):
    return fixture["client"].get(ACTIVATION, headers=headers(fixture, index))


def take_activation(fixture, *, worker="plan-activation", lease=30):
    work = plan_activation.claim(fixture["worker"], fixture["tenants"][0], worker, lease)
    assert work is not None
    return work


def pass_validation(fixture):
    generation, created = ready_generation(fixture)
    assert request_validation(fixture).status_code == 202
    assert finish_validation(fixture)["readiness_result"] == "passed"
    return generation, created


def pass_legacy_replacement_validation(fixture):
    previous, _ = legacy_inputs(fixture)
    mutate_and_project(fixture, None)
    while work := claim_index(fixture["worker"], fixture["tenants"][0], "legacy-index"):
        assert process_index(fixture["worker"], fixture["adapter"], work)
    assert create_plan(fixture).status_code == 201
    generation = construct(fixture).json()
    assert request_index(fixture).status_code == 202
    assert compiled_index_construction.process(
        fixture["worker"], fixture["adapter"], take_index(fixture)
    )
    assert request_rebuild(fixture).status_code == 202
    for _ in range(8):
        state = rebuild.process(
            fixture["worker"], take_rebuild(fixture), adapter=fixture["adapter"]
        )
        while work := claim_index(fixture["worker"], fixture["tenants"][0], "rebuild-index"):
            assert process_index(fixture["worker"], fixture["adapter"], work)
        if state == "rebuilt":
            break
        make_rebuild_due(fixture)
    assert state == "rebuilt"
    assert request_catchup(fixture).status_code == 202
    assert finish_catchup(fixture) == "caught_up"
    fixture["adapter"].request(
        "POST", f"/{generation['physical_index']}/_refresh"
    ).raise_for_status()
    assert request_validation(fixture).status_code == 202
    validation = finish_validation(fixture)
    assert validation["readiness_result"] == "passed", (
        validation["last_error_code"],
        validation["query_checks_passed"],
        validation["query_checks_failed"],
    )
    return str(previous), generation


def make_due(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.plan_generation_activation
              SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant AND status='retry_wait'"""),
            {"tenant": fixture["tenants"][0]},
        )


def test_successful_activation_is_closed_idempotent_and_canonical(indexing):
    generation, _ = pass_validation(indexing)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: request_activation(indexing), range(4)))
    assert sorted(response.status_code for response in responses) == [200, 200, 200, 202]
    bodies = [response.json() for response in responses]
    assert len({body["generation_activation_id"] for body in bodies}) == 1
    assert len({body["validation_id"] for body in bodies}) == 1
    assert all(body["status"] == "pending" for body in bodies)

    work = take_activation(indexing)
    assert plan_activation.process(indexing["worker"], indexing["adapter"], work) == "active"
    result = get_activation(indexing).json()
    assert result["status"] == "active"
    assert result["generation_id"] == generation["generation_id"]
    assert result["serving_generation_version"] == result["generation_version"] + 1
    assert result["activated_at"] is not None
    retry = request_activation(indexing)
    assert retry.status_code == 200
    assert retry.json()["duplicate"] is True
    assert retry.json()["generation_activation_id"] == result["generation_activation_id"]

    with indexing["admin"].connect() as connection:
        states = connection.execute(
            text("""SELECT generation_id,state FROM platform.search_generation
              WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        ).all()
        assert [(str(identifier), state) for identifier, state in states] == [
            (generation["generation_id"], "active")
        ]

    assert request_activation(indexing, index=1).status_code == 404
    assert get_activation(indexing, index=1).status_code == 404
    assert (
        request_activation(
            indexing, body={"generation_id": generation["generation_id"]}
        ).status_code
        == 400
    )
    schema = indexing["client"].get("/openapi.json").json()
    operation = schema["paths"][ACTIVATION_SCHEMA]["post"]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/PlanGenerationActivationRequest"
    }
    assert (
        schema["components"]["schemas"]["PlanGenerationActivationRequest"]["additionalProperties"]
        is False
    )


def test_activation_requires_current_passed_validation(indexing):
    ready_generation(indexing)
    missing = request_activation(indexing)
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "GENERATION_VALIDATION_REQUIRED"

    assert request_validation(indexing).status_code == 202
    pending = request_activation(indexing)
    assert pending.status_code == 409
    assert pending.json()["error"]["code"] == "GENERATION_VALIDATION_NOT_PASSED"


@pytest.mark.parametrize("invalidation", ["mutation", "authority"])
def test_needs_catchup_and_invalidated_validation_cannot_activate(indexing, invalidation):
    _, created = ready_generation(indexing)
    assert request_validation(indexing).status_code == 202
    if invalidation == "mutation":
        mutate_and_project(indexing, mutation("patch", created, event="post-d", title="After D"))
        assert step_validation(indexing) == "stale"
        assert finish_validation(indexing)["readiness_result"] == "needs_catchup"
    else:
        with indexing["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.ownership_scope
                  SET authority_generation=authority_generation+1 WHERE tenant_id=:tenant"""),
                {"tenant": indexing["tenants"][0]},
            )
        assert step_validation(indexing) == "superseded"
        assert finish_validation(indexing)["readiness_result"] == "invalidated"
    blocked = request_activation(indexing)
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "GENERATION_VALIDATION_NOT_PASSED"


def test_replacement_retains_previous_generation_and_index(indexing):
    previous, generation = pass_legacy_replacement_validation(indexing)
    assert request_activation(indexing).status_code == 202
    assert (
        plan_activation.process(indexing["worker"], indexing["adapter"], take_activation(indexing))
        == "active"
    )
    result = get_activation(indexing).json()
    assert result["previous_generation_id"] == previous
    with indexing["admin"].connect() as connection:
        states = {
            str(identifier): state
            for identifier, state in connection.execute(
                text("""SELECT generation_id,state FROM platform.search_generation
                  WHERE tenant_id=:tenant"""),
                {"tenant": indexing["tenants"][0]},
            )
        }
    assert states == {previous: "retained", generation["generation_id"]: "active"}
    assert (
        indexing["adapter"].request("HEAD", f"/sp-title-v1-{previous.replace('-', '')}").status_code
        == 200
    )


@pytest.mark.parametrize(
    "field", ["mutation_revision", "authority_generation", "scope_epoch", "placement_epoch"]
)
def test_change_after_passed_d_blocks_activation(indexing, field):
    _, created = pass_validation(indexing)
    if field == "mutation_revision":
        mutate_and_project(indexing, mutation("patch", created, event="post-d", title="After D"))
    else:
        table = "tenant" if field == "placement_epoch" else "ownership_scope"
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(f"UPDATE platform.{table} SET {field}={field}+1 WHERE tenant_id=:tenant"),
                {"tenant": indexing["tenants"][0]},
            )
    response = request_activation(indexing)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "GENERATION_VALIDATION_STALE"
    assert get_activation(indexing).status_code == 404


def test_drift_after_request_durably_invalidates_before_serving(indexing):
    generation, created = pass_validation(indexing)
    assert request_activation(indexing).status_code == 202
    mutate_and_project(
        indexing, mutation("patch", created, event="after-request", title="After request")
    )
    work = take_activation(indexing)
    assert plan_activation.process(indexing["worker"], indexing["adapter"], work) == "invalidated"
    result = get_activation(indexing).json()
    assert result["status"] == "invalidated"
    assert result["last_error_code"] == "GENERATION_VALIDATION_STALE"
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT state FROM platform.search_generation
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": indexing["tenants"][0], "generation": generation["generation_id"]},
            ).scalar_one()
            == "building"
        )


def test_transient_engine_failure_retries_then_activates(indexing, monkeypatch):
    pass_validation(indexing)
    assert request_activation(indexing).status_code == 202
    first = take_activation(indexing)
    original = indexing["adapter"].verify_compiled

    def unavailable(*args, **kwargs):
        raise EngineFailure("ENGINE_UNAVAILABLE")

    monkeypatch.setattr(indexing["adapter"], "verify_compiled", unavailable)
    with pytest.raises(EngineFailure, match="ENGINE_UNAVAILABLE"):
        plan_activation.process(indexing["worker"], indexing["adapter"], first)
    assert plan_activation.retry(indexing["worker"], first, "ENGINE_UNAVAILABLE")
    assert get_activation(indexing).json()["status"] == "retry_wait"
    monkeypatch.setattr(indexing["adapter"], "verify_compiled", original)
    make_due(indexing)
    second = take_activation(indexing)
    assert second["attempts"] == 2
    assert plan_activation.process(indexing["worker"], indexing["adapter"], second) == "active"


@pytest.mark.parametrize(
    "corruption", ["missing", "generation_owner", "compiled_digest", "contract_digest"]
)
def test_missing_or_wrong_owned_index_fails_without_serving(indexing, corruption):
    generation, _ = pass_validation(indexing)
    assert request_activation(indexing).status_code == 202
    work = take_activation(indexing)
    if corruption == "missing":
        delete_fixture_indexes(indexing["adapter"], [UUID(generation["generation_id"])])
        expected = "GENERATION_INDEX_MISSING"
    else:
        mapping = (
            indexing["adapter"]
            .request("GET", f"/{generation['physical_index']}/_mapping")
            .json()[generation["physical_index"]]["mappings"]
        )
        field = {
            "generation_owner": "generation_id",
            "compiled_digest": "compiled_semantic_digest",
            "contract_digest": "index_contract_digest",
        }[corruption]
        mapping["_meta"][field] = "wrong" if field == "generation_id" else "sha256:" + "0" * 64
        response = indexing["adapter"].request(
            "PUT",
            f"/{generation['physical_index']}/_mapping",
            json={"_meta": mapping["_meta"]},
        )
        assert response.status_code == 200, response.text
        expected = "GENERATION_MAPPING_MISMATCH"
    with pytest.raises(EngineFailure) as failure:
        plan_activation.process(indexing["worker"], indexing["adapter"], work)
    assert failure.value.code == expected
    assert failure.value.terminal
    assert plan_activation.retry(indexing["worker"], work, failure.value.code, terminal=True)
    assert get_activation(indexing).json()["status"] == "failed"
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT state FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": indexing["tenants"][0], "generation": generation["generation_id"]},
            ).scalar_one()
            == "building"
        )


def test_generation_lifecycle_and_version_change_blocks_activation(indexing):
    generation, _ = pass_validation(indexing)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.search_generation SET state='retired',version=version+1,
              epoch=epoch+1,retired_at=clock_timestamp()
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation["generation_id"]},
        )
    response = request_activation(indexing)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "GENERATION_VALIDATION_PROVENANCE_FAILURE"
    assert get_activation(indexing).status_code == 404


def test_expired_worker_cannot_complete_after_takeover(indexing):
    pass_validation(indexing)
    assert request_activation(indexing).status_code == 202
    stale = take_activation(indexing, worker="stale", lease=1)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.plan_generation_activation
              SET lease_until=clock_timestamp()-interval '1 second'
              WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        )
    current = take_activation(indexing, worker="current")
    with pytest.raises(LeaseLost):
        plan_activation.process(indexing["worker"], indexing["adapter"], stale)
    assert plan_activation.process(indexing["worker"], indexing["adapter"], current) == "active"


def test_rls_privileges_and_downgrade_preserve_activation_evidence(indexing):
    pass_validation(indexing)
    assert request_activation(indexing).status_code == 202
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT relrowsecurity AND relforcerowsecurity FROM pg_class
              WHERE oid='platform.plan_generation_activation_attempt'::regclass""")
        ).scalar_one()
        assert connection.execute(
            text(
                "SELECT 'security_invoker=true'=ANY(reloptions) FROM pg_class WHERE oid='platform.plan_generation_activation'::regclass"
            )
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege(
              'search_app','platform.plan_generation_activation','UPDATE')""")
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege(
              'search_worker','platform.plan_generation_activation','INSERT')""")
        ).scalar_one()

    spec = importlib.util.spec_from_file_location(
        "plan_activation_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0035_plan_bound_generation_activation.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain immutable plan-bound activation"):
                    migration.downgrade()
        finally:
            transaction.rollback()
