import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_compiled_index_construction import setup_generation
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_mutation_lifecycle import mutation
from test_plan_generation_rebuild import (
    complete_compiled_index,
    request_rebuild,
    take_rebuild,
)
from test_projection import claim as projection_claim
from test_projection import finish
from test_projection import projection as projection
from test_visibility_lifecycle import visibility

from search_platform.indexing import catchup, rebuild
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.projection.store import LeaseLost

CATCHUP = (
    "/v1/lexical-registries/catalog-default/activation-intents/activation-1/"
    "generation-plans/plan-1/generation/catch-up"
)
CATCHUP_SCHEMA = (
    "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/"
    "generation-plans/{plan_id}/generation/catch-up"
)


def request_catchup(fixture, *, index=0, body_value=None):
    return fixture["client"].post(
        CATCHUP,
        json={} if body_value is None else body_value,
        headers={**headers(fixture, index), "Idempotency-Key": "plan-1"},
    )


def get_catchup(fixture, *, index=0):
    return fixture["client"].get(CATCHUP, headers=headers(fixture, index))


def take_catchup(fixture, *, worker="plan-catchup", lease=30):
    work = catchup.claim(fixture["worker"], fixture["tenants"][0], worker, lease)
    assert work is not None
    return work


def make_catchup_due(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_catchup SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant AND status IN ('pending','retry_wait')"""),
            {"tenant": fixture["tenants"][0]},
        )


def complete_plan_rebuild(fixture):
    generation = complete_compiled_index(fixture)
    assert request_rebuild(fixture).status_code == 202
    for _ in range(8):
        state = rebuild.process(
            fixture["worker"], take_rebuild(fixture), adapter=fixture["adapter"]
        )
        while work := claim_index(fixture["worker"], fixture["tenants"][0], "plan-rebuild-index"):
            assert process_index(fixture["worker"], fixture["adapter"], work)
        if state == "rebuilt":
            return generation
    raise AssertionError("plan-bound rebuild did not complete")


def finish_catchup(fixture, *, limit=16):
    for _ in range(limit):
        result = catchup.process(
            fixture["worker"], take_catchup(fixture), adapter=fixture["adapter"]
        )
        while work := claim_index(fixture["worker"], fixture["tenants"][0], "plan-catchup-index"):
            assert process_index(fixture["worker"], fixture["adapter"], work)
        if result in ("caught_up", "superseded", "failed"):
            return result
    raise AssertionError("plan-bound catch-up did not complete")


def mutate_and_project(fixture, value):
    response = post(fixture, value)
    assert response.status_code == 202, response.text
    finish(fixture, projection_claim(fixture))
    return response.json()


def test_closed_plan_api_concurrent_retry_isolation_and_rebuild_gate(indexing):
    setup_generation(indexing)
    missing = request_catchup(indexing)
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "GENERATION_NOT_CATCHUP_READY"

    # Complete Task 8/9 for the already-created plan-bound generation.
    from test_compiled_index_construction import request_index, take

    from search_platform.configuration import compiled_index_construction

    assert request_index(indexing).status_code == 202
    assert compiled_index_construction.process(
        indexing["worker"], indexing["adapter"], take(indexing)
    )
    assert request_rebuild(indexing).status_code == 202
    assert (
        rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=indexing["adapter"])
        == "pending"
    )
    assert (
        rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=indexing["adapter"])
        == "rebuilt"
    )

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: request_catchup(indexing), range(4)))
    assert sorted(response.status_code for response in responses) == [200, 200, 200, 202]
    values = [response.json() for response in responses]
    assert len({value["target_digest"] for value in values}) == 1
    assert request_catchup(indexing, index=1).status_code == 404
    assert get_catchup(indexing, index=1).status_code == 404
    assert request_catchup(indexing, body_value={"target": []}).status_code == 400

    schema = indexing["client"].get("/openapi.json").json()
    operation = schema["paths"][CATCHUP_SCHEMA]["post"]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/PlanGenerationCatchupRequest"
    }
    assert (
        schema["components"]["schemas"]["PlanGenerationCatchupRequest"]["additionalProperties"]
        is False
    )


def test_immutable_target_starts_at_rebuild_baseline_and_later_write_stays_outside(indexing):
    created = mutate_and_project(indexing, None)
    generation = complete_plan_rebuild(indexing)
    second = mutate_and_project(
        indexing, mutation("patch", created, event="before-target", title="Target state")
    )
    requested = request_catchup(indexing)
    assert requested.status_code == 202, requested.text
    captured = requested.json()
    assert captured["starting_boundary"][0]["mutation_revision"] == 1
    assert captured["target_boundary"][0]["mutation_revision"] == 2

    mutate_and_project(
        indexing, mutation("patch", second, event="after-target", title="Later state")
    )
    current = get_catchup(indexing).json()
    assert current["target_digest"] == captured["target_digest"]
    assert current["target_boundary"] == captured["target_boundary"]
    assert finish_catchup(indexing) == "caught_up"

    completed = get_catchup(indexing).json()
    assert completed["target_boundary"][0]["mutation_revision"] == 2
    assert completed["converged_requirement_count"] == 1
    stored = indexing["adapter"].get_named(
        generation["physical_index"], indexing["tenants"][0], "same-item"
    )
    assert stored is not None and stored["_source"]["title"] == "Later state"
    with indexing["admin"].connect() as connection:
        state = connection.execute(
            text("""SELECT state,seeding_complete FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation["generation_id"]},
        ).one()
        assert state == ("building", True)
        for table in ("generation_validation", "generation_activation"):
            assert (
                connection.execute(
                    text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"),
                    {"tenant": indexing["tenants"][0]},
                ).scalar_one()
                == 0
            )


def test_delete_recreate_and_visibility_sequence_converges_to_current_incarnation(indexing):
    created = mutate_and_project(indexing, None)
    generation = complete_plan_rebuild(indexing)
    replaced = mutate_and_project(
        indexing, mutation("replace", created, event="replace", title="Replacement")
    )
    patched = mutate_and_project(
        indexing, mutation("patch", replaced, event="patch", title="Patched")
    )
    published = mutate_and_project(indexing, visibility(patched, True, "publish"))
    hidden = mutate_and_project(indexing, visibility(published, False, "hide"))
    visible = mutate_and_project(indexing, visibility(hidden, True, "show"))
    deleted = mutate_and_project(indexing, mutation("delete", visible, event="delete"))
    recreated = mutate_and_project(
        indexing, mutation("recreate", deleted, event="recreate", title="Recreated")
    )
    final = mutate_and_project(indexing, visibility(recreated, True, "publish-recreated"))
    assert request_catchup(indexing).status_code == 202
    assert finish_catchup(indexing) == "caught_up"

    stored = indexing["adapter"].get_named(
        generation["physical_index"], indexing["tenants"][0], "same-item"
    )
    assert stored is not None
    assert stored["_source"]["title"] == "Recreated"
    assert stored["_source"]["searchable"] is True
    assert stored["_source"]["incarnation"] == final["entity"]["incarnation"]


def test_changed_scope_scan_is_bounded_and_keyset_resumable(indexing):
    generation = complete_plan_rebuild(indexing)
    for number in range(3):
        mutate_and_project(
            indexing,
            body(
                event_id=f"catchup-{number}",
                entity={"type": "item", "id": f"item-{number}"},
                payload={"title": f"Catch-up {number}"},
            ),
        )
    assert request_catchup(indexing).status_code == 202
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_catchup SET batch_size=2
              WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        )
    assert (
        catchup.process(indexing["worker"], take_catchup(indexing), adapter=indexing["adapter"])
        == "pending"
    )
    first = get_catchup(indexing).json()
    assert first["phase"] == "scan"
    assert first["processed_count"] == 2
    assert first["cursor_item_id"] == "item-1"
    assert finish_catchup(indexing) == "caught_up"
    for number in range(3):
        assert (
            indexing["adapter"].get_named(
                generation["physical_index"], indexing["tenants"][0], f"item-{number}"
            )
            is not None
        )


def test_lost_index_ack_and_expired_catchup_lease_converge(indexing):
    created = mutate_and_project(indexing, None)
    complete_plan_rebuild(indexing)
    mutate_and_project(indexing, mutation("patch", created, event="lost", title="Durable"))
    assert request_catchup(indexing).status_code == 202

    stale = take_catchup(indexing, worker="stale", lease=1)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_catchup
              SET lease_until=clock_timestamp()-interval '1 second'
              WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        )
    current = take_catchup(indexing, worker="current")
    with pytest.raises(LeaseLost):
        catchup.process(indexing["worker"], stale, adapter=indexing["adapter"])
    assert catchup.process(indexing["worker"], current, adapter=indexing["adapter"]) == "pending"

    work = claim_index(indexing["worker"], indexing["tenants"][0], "lost-ack")
    assert work is not None
    assert not process_index(
        indexing["worker"],
        indexing["adapter"],
        work,
        after_write=lambda: (_ for _ in ()).throw(RuntimeError("lost ack")),
    )
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.index_work SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant AND state='retry_wait'"""),
            {"tenant": indexing["tenants"][0]},
        )
    retry = claim_index(indexing["worker"], indexing["tenants"][0], "retry")
    assert retry is not None and process_index(indexing["worker"], indexing["adapter"], retry)
    assert finish_catchup(indexing) == "caught_up"


def test_opensearch_outage_retries_and_ownership_mismatch_fails_closed(indexing):
    generation = complete_plan_rebuild(indexing)
    assert request_catchup(indexing).status_code == 202
    work = take_catchup(indexing)

    class Unavailable:
        def ready(self):
            raise EngineFailure("ENGINE_UNAVAILABLE")

    assert catchup.process(indexing["worker"], work, adapter=Unavailable()) == "retry_wait"
    waiting = get_catchup(indexing).json()
    assert waiting["last_error_code"] == "ENGINE_UNAVAILABLE"
    make_catchup_due(indexing)
    assert (
        catchup.process(indexing["worker"], take_catchup(indexing), adapter=indexing["adapter"])
        == "pending"
    )
    response = indexing["adapter"].request(
        "PUT",
        f"/{generation['physical_index']}/_mapping",
        json={"_meta": {"tenant_id": "foreign"}},
    )
    assert response.status_code == 200
    assert (
        catchup.process(indexing["worker"], take_catchup(indexing), adapter=indexing["adapter"])
        == "failed"
    )
    failed = get_catchup(indexing).json()
    assert failed["last_error_code"] == "GENERATION_MAPPING_MISMATCH"
    assert failed["processed_count"] == 0


def test_database_immutability_rls_privileges_and_downgrade_retention(indexing):
    complete_plan_rebuild(indexing)
    assert request_catchup(indexing).status_code == 202
    tenant = indexing["tenants"][0]
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_catchup SET target_boundary='[]'::jsonb
              WHERE tenant_id=:tenant"""),
            {"tenant": tenant},
        )
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT relrowsecurity AND relforcerowsecurity FROM pg_class
              WHERE oid='platform.generation_catchup_attempt'::regclass""")
        ).scalar_one()
        assert connection.execute(
            text(
                "SELECT 'security_invoker=true'=ANY(reloptions) FROM pg_class WHERE oid='platform.generation_catchup'::regclass"
            )
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege(
              'search_app','platform.generation_catchup','UPDATE')""")
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege(
              'search_worker','platform.generation_catchup','INSERT')""")
        ).scalar_one()

    spec = importlib.util.spec_from_file_location(
        "plan_catchup_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0033_plan_bound_generation_catchup.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain plan-bound generation catch-up"):
                    migration.downgrade()
        finally:
            transaction.rollback()


def test_proof_lookup_upgrade_roundtrip_preserves_populated_authority_and_privileges(indexing):
    complete_plan_rebuild(indexing)
    assert request_catchup(indexing).status_code == 202
    assert finish_catchup(indexing) == "caught_up"
    spec = importlib.util.spec_from_file_location(
        "bounded_proof_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0060_bounded_generation_proof_lookup.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            authority = (
                connection.execute(
                    text(
                        "SELECT row_to_json(c) FROM platform.generation_catchup c WHERE tenant_id=:t"
                    ),
                    {"t": indexing["tenants"][0]},
                )
                .scalars()
                .all()
            )
            function = text("""SELECT proowner,prosecdef,proacl::text,proconfig,
                pg_get_functiondef(oid) FROM pg_proc
                WHERE oid='platform.guard_plan_generation_catchup()'::regprocedure""")
            before = connection.execute(function).one()
            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
                assert connection.execute(function).one()[:4] == before[:4]
                migration.upgrade()
            assert connection.execute(function).one() == before
            assert (
                connection.execute(
                    text(
                        "SELECT row_to_json(c) FROM platform.generation_catchup c WHERE tenant_id=:t"
                    ),
                    {"t": indexing["tenants"][0]},
                )
                .scalars()
                .all()
                == authority
            )
        finally:
            transaction.rollback()
