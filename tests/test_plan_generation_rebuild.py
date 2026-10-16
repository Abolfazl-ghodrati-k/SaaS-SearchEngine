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
from test_compiled_index_construction import (
    request_index,
    setup_generation,
)
from test_compiled_index_construction import (
    take as take_index_build,
)
from test_indexing import finish_fixture_construction
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_projection import claim as projection_claim
from test_projection import finish, revision_two
from test_projection import projection as projection

from search_platform.configuration import compiled_index_construction
from search_platform.indexing import rebuild
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.infrastructure.opensearch import EngineFailure

REBUILD = (
    "/v1/lexical-registries/catalog-default/activation-intents/activation-1/"
    "generation-plans/plan-1/generation/rebuild"
)
REBUILD_SCHEMA = (
    "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/"
    "generation-plans/{plan_id}/generation/rebuild"
)


def request_rebuild(fixture, *, index=0, body_value=None):
    return fixture["client"].post(
        REBUILD,
        json={} if body_value is None else body_value,
        headers={**headers(fixture, index), "Idempotency-Key": "plan-1"},
    )


def get_rebuild(fixture, *, index=0):
    return fixture["client"].get(REBUILD, headers=headers(fixture, index))


def complete_compiled_index(fixture):
    generation = setup_generation(fixture)
    assert request_index(fixture).status_code == 202
    work = take_index_build(fixture)
    succeeded = finish_fixture_construction(fixture, work)
    with fixture["admin"].connect() as connection:
        diagnostic = (
            connection.execute(
                text(
                    "SELECT status, attempts, last_error_code FROM platform.generation_index_construction "
                    "WHERE tenant_id=:tenant AND generation_id=:generation"
                ),
                {"tenant": fixture["tenants"][0], "generation": generation["generation_id"]},
            )
            .mappings()
            .one()
        )
    assert succeeded, dict(diagnostic)
    return generation


def take_rebuild(fixture, *, worker="plan-rebuild", lease=30):
    work = rebuild.claim(fixture["worker"], fixture["tenants"][0], worker, lease)
    assert work is not None
    return work


def make_rebuild_due(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_rebuild SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant AND status IN ('pending','retry_wait')"""),
            {"tenant": fixture["tenants"][0]},
        )


def make_index_due(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.index_work SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant AND state='retry_wait'"""),
            {"tenant": fixture["tenants"][0]},
        )


def test_closed_plan_api_exact_retry_isolation_and_task8_eligibility(indexing):
    setup_generation(indexing)
    missing = request_rebuild(indexing)
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "GENERATION_NOT_REBUILDABLE"

    assert request_index(indexing).status_code == 202
    build = take_index_build(indexing)
    assert compiled_index_construction.process(indexing["worker"], indexing["adapter"], build)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: request_rebuild(indexing), range(4)))
    assert sorted(response.status_code for response in responses) == [200, 200, 200, 202]
    values = [response.json() for response in responses]
    assert len({value["baseline_digest"] for value in values}) == 1
    assert len({value["generation_id"] for value in values}) == 1
    assert request_rebuild(indexing, index=1).status_code == 404
    assert get_rebuild(indexing, index=1).status_code == 404
    assert request_rebuild(indexing, body_value={"physical_index": "forbidden"}).status_code == 400

    schema = indexing["client"].get("/openapi.json").json()
    operation = schema["paths"][REBUILD_SCHEMA]["post"]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/PlanGenerationRebuildRequest"
    }
    assert (
        schema["components"]["schemas"]["PlanGenerationRebuildRequest"]["additionalProperties"]
        is False
    )


def test_baseline_is_stable_and_later_mutation_is_outside_boundary(indexing):
    assert post(indexing).status_code == 202
    finish(indexing, projection_claim(indexing))
    complete_compiled_index(indexing)
    requested = request_rebuild(indexing)
    assert requested.status_code == 202, requested.text
    baseline = requested.json()
    assert baseline["boundary"][0]["mutation_revision"] == 1
    assert baseline["baseline_item_upper_bound"] == "same-item"

    revision_two(indexing)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.ownership_scope
              SET mutation_revision=mutation_revision+1 WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        )
    current = get_rebuild(indexing).json()
    assert current["baseline_digest"] == baseline["baseline_digest"]
    assert current["boundary"] == baseline["boundary"]
    with indexing["admin"].connect() as connection:
        revision = connection.execute(
            text("SELECT mutation_revision FROM platform.ownership_scope WHERE tenant_id=:tenant"),
            {"tenant": indexing["tenants"][0]},
        ).scalar_one()
    assert revision == 2
    assert revision > baseline["boundary"][0]["mutation_revision"]


def test_bounded_population_uses_exact_compiled_index_and_stops_before_catchup(indexing):
    for number in range(3):
        assert (
            post(
                indexing,
                body(
                    event_id=f"event-{number}",
                    entity={"type": "item", "id": f"item-{number}"},
                    payload={"title": f"Title {number}"},
                ),
            ).status_code
            == 202
        )
        finish(indexing, projection_claim(indexing))
    generation = complete_compiled_index(indexing)
    assert request_rebuild(indexing).status_code == 202
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_rebuild SET batch_size=2
              WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        )

    assert (
        rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=indexing["adapter"])
        == "pending"
    )
    first = get_rebuild(indexing).json()
    assert first["phase"] == "scan" and first["processed_count"] == 2
    assert first["cursor_item_id"] == "item-1"
    assert (
        rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=indexing["adapter"])
        == "pending"
    )
    assert get_rebuild(indexing).json()["phase"] == "drain"

    for _ in range(3):
        work = claim_index(indexing["worker"], indexing["tenants"][0], "compiled-population")
        assert work is not None
        assert process_index(indexing["worker"], indexing["adapter"], work)
    assert (
        rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=indexing["adapter"])
        == "rebuilt"
    )
    completed = get_rebuild(indexing).json()
    assert completed["populated_count"] == 3
    assert completed["index_verified_at"] is not None
    assert completed["completed_at"] is not None
    for number in range(3):
        stored = indexing["adapter"].get_named(
            generation["physical_index"], indexing["tenants"][0], f"item-{number}"
        )
        assert stored is not None
    with indexing["admin"].connect() as connection:
        row = connection.execute(
            text("""SELECT state,seeding_complete FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation["generation_id"]},
        ).one()
        assert row == ("building", False)
        for table in ("generation_catchup", "generation_validation", "generation_activation"):
            assert (
                connection.execute(
                    text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"),
                    {"tenant": indexing["tenants"][0]},
                ).scalar_one()
                == 0
            )


def test_lost_index_ack_retries_idempotently_and_rebuild_resumes(indexing):
    assert post(indexing).status_code == 202
    finish(indexing, projection_claim(indexing))
    generation = complete_compiled_index(indexing)
    assert request_rebuild(indexing).status_code == 202
    assert (
        rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=indexing["adapter"])
        == "pending"
    )
    work = claim_index(indexing["worker"], indexing["tenants"][0], "lost-ack")
    assert work is not None
    assert not process_index(
        indexing["worker"],
        indexing["adapter"],
        work,
        after_write=lambda: (_ for _ in ()).throw(RuntimeError("lost ack")),
    )
    assert (
        indexing["adapter"].get_named(
            generation["physical_index"], indexing["tenants"][0], "same-item"
        )
        is not None
    )
    make_index_due(indexing)
    retry = claim_index(indexing["worker"], indexing["tenants"][0], "retry")
    assert retry is not None and process_index(indexing["worker"], indexing["adapter"], retry)
    assert (
        rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=indexing["adapter"])
        == "rebuilt"
    )


def test_compiled_ownership_mismatch_fails_closed_before_population(indexing):
    generation = complete_compiled_index(indexing)
    assert request_rebuild(indexing).status_code == 202
    response = indexing["adapter"].request(
        "PUT",
        f"/{generation['physical_index']}/_mapping",
        json={"_meta": {"tenant_id": "foreign"}},
    )
    assert response.status_code == 200
    assert (
        rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=indexing["adapter"])
        == "failed"
    )
    status = get_rebuild(indexing).json()
    assert status["last_error_code"] == "GENERATION_MAPPING_MISMATCH"
    assert status["processed_count"] == status["enqueued_count"] == 0


def test_opensearch_outage_retries_before_scan_then_recovers(indexing):
    complete_compiled_index(indexing)
    assert request_rebuild(indexing).status_code == 202

    class Unavailable:
        def ready(self):
            raise EngineFailure("ENGINE_UNAVAILABLE")

    assert rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=Unavailable()) == (
        "retry_wait"
    )
    waiting = get_rebuild(indexing).json()
    assert waiting["last_error_code"] == "ENGINE_UNAVAILABLE"
    assert waiting["cursor_item_id"] == "" and waiting["processed_count"] == 0
    make_rebuild_due(indexing)
    assert (
        rebuild.process(indexing["worker"], take_rebuild(indexing), adapter=indexing["adapter"])
        == "pending"
    )


def test_baseline_is_database_immutable_rls_scoped_and_downgrade_retained(indexing):
    complete_compiled_index(indexing)
    assert request_rebuild(indexing).status_code == 202
    tenant = indexing["tenants"][0]
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_rebuild SET boundary='[]'::jsonb
              WHERE tenant_id=:tenant"""),
            {"tenant": tenant},
        )
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT relrowsecurity AND relforcerowsecurity FROM pg_class
              WHERE oid='platform.generation_rebuild'::regclass""")
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege(
              'search_app','platform.generation_rebuild','UPDATE')""")
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege(
              'search_worker','platform.generation_rebuild','INSERT')""")
        ).scalar_one()

    spec = importlib.util.spec_from_file_location(
        "plan_rebuild_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0032_generation_rebuild_population.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain plan-bound generation rebuild"):
                    migration.downgrade()
        finally:
            transaction.rollback()
