import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_compiled_index_construction import request_index
from test_compiled_index_construction import take as take_index
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_mutation_lifecycle import mutation
from test_plan_generation_catchup import (
    complete_plan_rebuild,
    finish_catchup,
    mutate_and_project,
    request_catchup,
)
from test_plan_generation_rebuild import request_rebuild, take_rebuild
from test_projection import projection as projection

from search_platform.configuration import compiled_index_construction
from search_platform.indexing import rebuild, validation
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.projection.store import LeaseLost

VALIDATION = (
    "/v1/lexical-registries/catalog-default/activation-intents/activation-1/"
    "generation-plans/plan-1/generation/validation"
)
VALIDATION_SCHEMA = (
    "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/"
    "generation-plans/{plan_id}/generation/validation"
)


def request_validation(fixture, *, index=0, body_value=None):
    return fixture["client"].post(
        VALIDATION,
        json={} if body_value is None else body_value,
        headers={**headers(fixture, index), "Idempotency-Key": "plan-1"},
    )


def get_validation(fixture, *, index=0):
    return fixture["client"].get(VALIDATION, headers=headers(fixture, index))


def make_due(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_validation SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant AND status IN ('pending','retry_wait')"""),
            {"tenant": fixture["tenants"][0]},
        )


def take_validation(fixture, *, worker="plan-validation", lease=30):
    work = validation.claim(fixture["worker"], fixture["tenants"][0], worker, lease)
    assert work is not None
    return work


def step_validation(fixture):
    work = take_validation(fixture)
    try:
        return validation.process(fixture["worker"], fixture["adapter"], work)
    except EngineFailure as exc:
        assert validation.retry(fixture["worker"], work, exc.code, terminal=exc.terminal)
        return "failed" if exc.terminal else "retry_wait"


def finish_validation(fixture, *, limit=20):
    for _ in range(limit):
        state = get_validation(fixture).json()
        if state["status"] in ("validated", "stale", "superseded", "failed"):
            return state
        make_due(fixture)
        step_validation(fixture)
    raise AssertionError("plan-bound validation did not terminate")


def ready_generation(fixture):
    created = mutate_and_project(fixture, None)
    generation = complete_plan_rebuild(fixture)
    assert request_catchup(fixture).status_code == 202
    assert finish_catchup(fixture) == "caught_up"
    fixture["adapter"].request(
        "POST", f"/{generation['physical_index']}/_refresh"
    ).raise_for_status()
    return generation, created


def test_closed_api_concurrent_retry_isolation_and_prerequisite_gate(indexing):
    from test_compiled_index_construction import setup_generation

    setup_generation(indexing)
    missing = request_validation(indexing)
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "GENERATION_NOT_VALIDATION_READY"

    assert request_index(indexing).status_code == 202
    assert compiled_index_construction.process(
        indexing["worker"], indexing["adapter"], take_index(indexing)
    )
    assert request_rebuild(indexing).status_code == 202
    for _ in range(3):
        if (
            rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=indexing["adapter"])
            == "rebuilt"
        ):
            break
    assert request_catchup(indexing).status_code == 202
    assert finish_catchup(indexing) == "caught_up"
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: request_validation(indexing), range(4)))
    assert sorted(response.status_code for response in responses) == [200, 200, 200, 202]
    values = [response.json() for response in responses]
    assert len({value["validation_id"] for value in values}) == 1
    assert len({value["observation_digest"] for value in values}) == 1
    assert request_validation(indexing, index=1).status_code == 404
    assert get_validation(indexing, index=1).status_code == 404
    assert request_validation(indexing, body_value={"observation": []}).status_code == 400

    schema = indexing["client"].get("/openapi.json").json()
    operation = schema["paths"][VALIDATION_SCHEMA]["post"]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/PlanGenerationValidationRequest"
    }
    assert (
        schema["components"]["schemas"]["PlanGenerationValidationRequest"]["additionalProperties"]
        is False
    )


def test_no_post_c_drift_passes_without_serving_or_activation(indexing):
    generation, _ = ready_generation(indexing)
    requested = request_validation(indexing)
    assert requested.status_code == 202, requested.text
    captured = requested.json()
    assert captured["observation_classification"] == "no_drift"
    result = finish_validation(indexing)
    assert result["status"] == "validated"
    assert result["readiness_result"] == "passed"
    assert result["index_verified_at"] is not None
    assert result["convergence_verified_at"] is not None
    assert result["validation_observation"] == captured["validation_observation"]

    with indexing["admin"].connect() as connection:
        row = connection.execute(
            text("""SELECT state,seeding_complete,activated_at FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation["generation_id"]},
        ).one()
        assert row == ("building", True, None)
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.generation_activation WHERE tenant_id=:tenant"),
                {"tenant": indexing["tenants"][0]},
            ).scalar_one()
            == 0
        )

    blocked = indexing["client"].post(
        f"/v1/generations/{generation['generation_id']}/activate",
        headers={**headers(indexing), "Idempotency-Key": "00000000-0000-4000-8000-000000000001"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "PLAN_BOUND_ACTIVATION_REQUIRED"


def test_ordinary_post_c_mutation_requires_explicit_new_catchup(indexing):
    generation, created = ready_generation(indexing)
    mutate_and_project(
        indexing, mutation("patch", created, event="after-c", title="Not covered by C")
    )
    requested = request_validation(indexing)
    assert requested.status_code == 202
    captured = requested.json()
    assert captured["observation_classification"] == "ordinary_drift"
    assert captured["validation_observation"][0]["mutation_revision"] > get_catchup_target(indexing)
    assert step_validation(indexing) == "stale"
    result = get_validation(indexing).json()
    assert result["readiness_result"] == "needs_catchup"
    assert result["last_error_code"] == "POST_C_MUTATION_REQUIRES_CATCHUP"
    assert result["validation_observation"] == captured["validation_observation"]
    stored = indexing["adapter"].get_named(
        generation["physical_index"], indexing["tenants"][0], "same-item"
    )
    assert stored is not None and stored["_source"]["title"] != "Not covered by C"


def get_catchup_target(fixture):
    with fixture["admin"].connect() as connection:
        return int(
            connection.execute(
                text("""SELECT (target_boundary->0->>'mutation_revision')::bigint
                  FROM platform.generation_catchup WHERE tenant_id=:tenant"""),
                {"tenant": fixture["tenants"][0]},
            ).scalar_one()
        )


def test_post_d_mutation_leaves_observation_immutable_and_stales_attempt(indexing):
    _, created = ready_generation(indexing)
    requested = request_validation(indexing).json()
    assert requested["observation_classification"] == "no_drift"
    mutate_and_project(indexing, mutation("patch", created, event="after-d", title="After D"))
    assert step_validation(indexing) == "stale"
    result = get_validation(indexing).json()
    assert result["readiness_result"] == "needs_catchup"
    assert result["last_error_code"] == "VALIDATION_BOUNDARY_STALE"
    assert result["validation_observation"] == requested["validation_observation"]
    retry = request_validation(indexing).json()
    assert retry["duplicate"] is True
    assert retry["validation_id"] == requested["validation_id"]
    assert retry["validation_observation"] == requested["validation_observation"]


@pytest.mark.parametrize("field", ["authority_generation", "scope_epoch", "placement_epoch"])
def test_post_c_authority_and_topology_changes_are_invalidated(indexing, field):
    ready_generation(indexing)
    with indexing["admin"].begin() as connection:
        if field == "placement_epoch":
            connection.execute(
                text("""UPDATE platform.tenant SET placement_epoch=placement_epoch+1
                  WHERE tenant_id=:tenant"""),
                {"tenant": indexing["tenants"][0]},
            )
        else:
            connection.execute(
                text(f"""UPDATE platform.ownership_scope SET {field}={field}+1
                  WHERE tenant_id=:tenant"""),
                {"tenant": indexing["tenants"][0]},
            )
    requested = request_validation(indexing)
    assert requested.status_code == 202, requested.text
    assert requested.json()["observation_classification"] == "authority_invalidation"
    assert step_validation(indexing) == "superseded"
    result = get_validation(indexing).json()
    assert result["readiness_result"] == "invalidated"
    assert result["last_error_code"] == "POST_C_AUTHORITY_INVALIDATION"


def test_engine_outage_retries_and_expired_lease_is_fenced(indexing, monkeypatch):
    ready_generation(indexing)
    assert request_validation(indexing).status_code == 202
    stale = take_validation(indexing, worker="stale", lease=1)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_validation
              SET lease_until=clock_timestamp()-interval '1 second'
              WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        )
    current = take_validation(indexing, worker="current")
    with pytest.raises(LeaseLost):
        validation.process(indexing["worker"], indexing["adapter"], stale)

    original = indexing["adapter"].verify_compiled

    def unavailable(*args, **kwargs):
        raise EngineFailure("ENGINE_UNAVAILABLE")

    monkeypatch.setattr(indexing["adapter"], "verify_compiled", unavailable)
    with pytest.raises(EngineFailure) as failure:
        validation.process(indexing["worker"], indexing["adapter"], current)
    assert failure.value.code == "ENGINE_UNAVAILABLE" and not failure.value.terminal
    assert validation.retry(indexing["worker"], current, failure.value.code)
    assert get_validation(indexing).json()["status"] == "retry_wait"
    monkeypatch.setattr(indexing["adapter"], "verify_compiled", original)
    assert finish_validation(indexing)["readiness_result"] == "passed"


def test_database_immutability_rls_privileges_and_downgrade_retention(indexing):
    ready_generation(indexing)
    assert request_validation(indexing).status_code == 202
    tenant = indexing["tenants"][0]
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_validation SET validation_boundary='[]'::jsonb
              WHERE tenant_id=:tenant"""),
            {"tenant": tenant},
        )
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT relrowsecurity AND relforcerowsecurity FROM pg_class
              WHERE oid='platform.generation_validation_attempt'::regclass""")
        ).scalar_one()
        assert connection.execute(
            text(
                "SELECT 'security_invoker=true'=ANY(reloptions) FROM pg_class WHERE oid='platform.generation_validation'::regclass"
            )
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege(
              'search_app','platform.generation_validation','UPDATE')""")
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege(
              'search_worker','platform.generation_validation','INSERT')""")
        ).scalar_one()

    spec = importlib.util.spec_from_file_location(
        "plan_validation_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0034_plan_bound_generation_validation.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain plan-bound generation validation"):
                    migration.downgrade()
        finally:
            transaction.rollback()
