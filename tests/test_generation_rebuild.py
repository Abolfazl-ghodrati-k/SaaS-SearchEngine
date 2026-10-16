from uuid import UUID, uuid4

import pytest
from generation_test_support import prepare_legacy_fixture as prepare
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_indexing import indexing as indexing_fixture
from test_mutation_lifecycle import mutation
from test_projection import claim as projection_claim
from test_projection import finish, revision_two
from test_projection import projection as projection_fixture

from search_platform.indexing.generations import create, retire, seed
from search_platform.indexing.rebuild import claim as claim_rebuild
from search_platform.indexing.rebuild import process as process_rebuild
from search_platform.indexing.rebuild import retry as retry_rebuild
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.projection.store import LeaseLost

indexing = indexing_fixture
projection = projection_fixture
setup = setup_fixture


def managed_generation(fixture, tenant_index=0, identifier=None):
    tenant = fixture["tenants"][tenant_index]
    generation = identifier
    if generation is None:
        generation = create(fixture["admin"], tenant)
        prepare(fixture["worker"], fixture["adapter"], tenant, generation)
    else:
        with fixture["admin"].connect() as connection:
            exists = connection.execute(
                text("""SELECT 1 FROM platform.search_generation
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": tenant, "generation": generation},
            ).scalar_one_or_none()
        if exists is None:
            create(fixture["admin"], tenant, generation)
            prepare(fixture["worker"], fixture["adapter"], tenant, generation)
    response = fixture["client"].post(
        f"/v1/generations/{generation}/rebuild",
        headers={"Authorization": f"Bearer {fixture['tokens'][tenant_index]}"},
    )
    assert response.status_code == 202, response.text
    return generation, response.json()


def due_rebuild(fixture, tenant_index=0):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_rebuild SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant"""),
            {"tenant": fixture["tenants"][tenant_index]},
        )


def due_index(fixture, tenant_index=0):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.index_work SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant"""),
            {"tenant": fixture["tenants"][tenant_index]},
        )


def rebuild_row(fixture, generation):
    with fixture["admin"].connect() as connection:
        return (
            connection.execute(
                text("""SELECT * FROM platform.generation_rebuild
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": fixture["tenants"][0], "generation": generation},
            )
            .mappings()
            .one()
        )


def take_rebuild(fixture, tenant_index=0, lease=30, worker="rebuild-test"):
    work = claim_rebuild(fixture["worker"], fixture["tenants"][tenant_index], worker, lease)
    assert work is not None
    return work


def test_missing_materialization_waits_then_drains_real_index_completion(indexing):
    accepted = post(indexing)
    assert accepted.status_code == 202
    generation, _ = managed_generation(indexing)

    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "retry_wait"
    waiting = rebuild_row(indexing, generation)
    assert waiting["cursor_item_id"] == ""
    assert waiting["processed_count"] == waiting["enqueued_count"] == 0
    assert waiting["last_error_code"] == "MATERIALIZATION_NOT_CURRENT"

    finish(indexing, projection_claim(indexing))
    due_rebuild(indexing)
    first_result = process_rebuild(indexing["worker"], take_rebuild(indexing))
    assert first_result == "pending", rebuild_row(indexing, generation)["last_error_code"]
    scanning_complete = rebuild_row(indexing, generation)
    assert scanning_complete["phase"] == "drain"
    assert scanning_complete["status"] == "pending"
    assert scanning_complete["processed_count"] == 1
    assert scanning_complete["enqueued_count"] == 0

    due_rebuild(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"
    work = claim_index(indexing["worker"], indexing["tenants"][0], "index-test")
    assert work is not None and process_index(indexing["worker"], indexing["adapter"], work)
    due_rebuild(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "rebuilt"
    assert indexing["adapter"].get(generation, indexing["tenants"][0], "same-item") is not None


def test_authorization_boundary_legacy_seed_and_activation_guards(indexing):
    tenant = indexing["tenants"][0]
    generation = create(indexing["admin"], tenant)
    prepare(indexing["worker"], indexing["adapter"], tenant, generation)
    forbidden = indexing["client"].post(
        f"/v1/generations/{generation}/rebuild",
        headers={"Authorization": f"Bearer {indexing['other']}"},
    )
    assert forbidden.status_code == 403

    generation, status = managed_generation(indexing, identifier=generation)
    assert status["boundary"] == [
        {
            "source_id": "source",
            "scope_id": "items",
            "mutation_revision": 0,
            "authority_generation": 1,
            "scope_epoch": 1,
            "placement_epoch": 1,
        }
    ]
    denied_read = indexing["client"].get(
        f"/v1/generations/{generation}/rebuild",
        headers={"Authorization": f"Bearer {indexing['other']}"},
    )
    assert denied_read.status_code == 403

    seed(indexing["worker"], tenant, generation)
    with indexing["admin"].connect() as connection:
        assert not connection.execute(
            text("""SELECT seeding_complete FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": tenant, "generation": generation},
        ).scalar_one()
    activation = indexing["client"].post(
        f"/v1/generations/{generation}/activate",
        headers={
            **{"Authorization": f"Bearer {indexing['tokens'][0]}"},
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert activation.status_code == 409
    assert activation.json()["error"]["code"] == "NOT_READY"

    first_result = process_rebuild(indexing["worker"], take_rebuild(indexing))
    assert first_result == "pending", rebuild_row(indexing, generation)["last_error_code"]
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "rebuilt"
    activation = indexing["client"].post(
        f"/v1/generations/{generation}/activate",
        headers={
            "Authorization": f"Bearer {indexing['tokens'][0]}",
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert activation.status_code == 409
    assert activation.json()["error"]["code"] == "NOT_READY"


def test_set_based_multi_item_enqueue_and_duplicate_incremental_convergence(indexing):
    for number in range(3):
        response = post(
            indexing,
            body(
                event_id=f"event-{number}",
                entity={"type": "item", "id": f"item-{number}"},
                payload={"title": f"Title {number}"},
            ),
        )
        assert response.status_code == 202
        finish(indexing, projection_claim(indexing))

    generation, _ = managed_generation(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"
    row = rebuild_row(indexing, generation)
    assert row["processed_count"] == row["enqueued_count"] == 3
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.generation_rebuild_item
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": indexing["tenants"][0], "generation": generation},
            ).scalar_one()
            == 3
        )
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.index_work
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": indexing["tenants"][0], "generation": generation},
            ).scalar_one()
            == 3
        )

    fourth = post(
        indexing,
        body(
            event_id="event-3",
            entity={"type": "item", "id": "item-3"},
            payload={"title": "Title 3"},
        ),
    )
    assert fourth.status_code == 202
    finish(indexing, projection_claim(indexing))
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.index_work
              WHERE tenant_id=:tenant AND generation_id=:generation AND item_id='item-3'"""),
                {"tenant": indexing["tenants"][0], "generation": generation},
            ).scalar_one()
            == 1
        )


def test_stale_revision_does_not_advance_cursor(indexing):
    assert post(indexing).status_code == 202
    finish(indexing, projection_claim(indexing))
    revision_two(indexing)
    generation, _ = managed_generation(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "retry_wait"
    assert rebuild_row(indexing, generation)["cursor_item_id"] == ""
    finish(indexing, projection_claim(indexing))
    due_rebuild(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"


def test_publication_state_lag_waits_for_current_materialization(indexing):
    assert post(indexing).status_code == 202
    finish(indexing, projection_claim(indexing))
    published = indexing["client"].post(
        "/v1/publications",
        json={
            "schema_version": "1.0",
            "publication_id": "rebuild-publication",
            "authority_generation": 1,
            "scope_epoch": 1,
            "scope": {"scope_id": "items", "item_ids": ["same-item"]},
        },
        headers={"Authorization": f"Bearer {indexing['tokens'][0]}"},
    )
    assert published.status_code == 202, published.text
    generation, _ = managed_generation(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "retry_wait"
    assert rebuild_row(indexing, generation)["cursor_item_id"] == ""
    finish(indexing, projection_claim(indexing))
    due_rebuild(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"


def test_tombstone_recreation_uses_current_incarnation(indexing):
    created = post(indexing).json()
    finish(indexing, projection_claim(indexing))
    deleted = post(indexing, mutation("delete", created, event="delete")).json()
    finish(indexing, projection_claim(indexing))
    recreated_response = post(
        indexing, mutation("recreate", deleted, event="recreate", title="Recreated")
    )
    assert recreated_response.status_code == 202
    recreated = recreated_response.json()
    finish(indexing, projection_claim(indexing))
    generation, _ = managed_generation(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"
    with indexing["admin"].connect() as connection:
        required = connection.execute(
            text("""SELECT required_incarnation,required_canonical_revision
              FROM platform.generation_rebuild_item WHERE tenant_id=:tenant
                AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        ).one()
    assert required[0] == UUID(recreated["entity"]["incarnation"])
    assert required[1] == 3


def test_higher_projection_revision_satisfies_lower_baseline(indexing):
    assert post(indexing).status_code == 202
    finish(indexing, projection_claim(indexing))
    generation, _ = managed_generation(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"
    revision_two(indexing)
    finish(indexing, projection_claim(indexing))
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.index_work SET next_attempt_at=clock_timestamp()+interval '1 hour'
              WHERE tenant_id=:tenant AND generation_id=:generation AND projection_revision=1"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        )
    newer = claim_index(indexing["worker"], indexing["tenants"][0], "newer")
    assert newer is not None and newer["projection_revision"] == 2
    assert process_index(indexing["worker"], indexing["adapter"], newer)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "rebuilt"


def test_opensearch_retry_and_quarantine_block_false_success(indexing, monkeypatch):
    assert post(indexing).status_code == 202
    finish(indexing, projection_claim(indexing))
    generation, _ = managed_generation(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"
    work = claim_index(indexing["worker"], indexing["tenants"][0], "outage")
    assert work is not None

    original_ready = indexing["adapter"].ready

    def unavailable():
        raise EngineFailure("ENGINE_UNAVAILABLE")

    monkeypatch.setattr(indexing["adapter"], "ready", unavailable)
    assert not process_index(indexing["worker"], indexing["adapter"], work)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"
    assert rebuild_row(indexing, generation)["status"] == "pending"

    monkeypatch.setattr(indexing["adapter"], "ready", original_ready)
    due_index(indexing)
    recovered = claim_index(indexing["worker"], indexing["tenants"][0], "recovered")
    assert recovered is not None and process_index(
        indexing["worker"], indexing["adapter"], recovered
    )
    due_rebuild(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "rebuilt"

    second = create(indexing["admin"], indexing["tenants"][0])
    prepare(indexing["worker"], indexing["adapter"], indexing["tenants"][0], second)
    managed_generation(indexing, identifier=second)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.index_work SET state='quarantined',last_error_code='TEST'
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": second},
        )
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "failed"
    assert rebuild_row(indexing, second)["last_error_code"] == "BASELINE_INDEX_FAILED"


def test_retry_terminal_failure_stale_lease_and_persisted_supersession(indexing):
    generation, _ = managed_generation(indexing)
    transient = take_rebuild(indexing)
    assert retry_rebuild(indexing["worker"], transient, "TRANSIENT")
    row = rebuild_row(indexing, generation)
    assert row["status"] == "retry_wait" and row["next_attempt_at"] > row["updated_at"]
    due_rebuild(indexing)
    terminal = take_rebuild(indexing)
    assert retry_rebuild(indexing["worker"], terminal, "DETERMINISTIC", terminal=True)
    assert rebuild_row(indexing, generation)["status"] == "failed"

    other, _ = managed_generation(indexing)
    stale = take_rebuild(indexing, lease=1, worker="stale")
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_rebuild SET lease_until=clock_timestamp()-interval '1 second'
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": other},
        )
    current = take_rebuild(indexing, worker="current")
    with pytest.raises(LeaseLost):
        process_rebuild(indexing["worker"], stale)
    assert rebuild_row(indexing, other)["lease_token"] == current["lease_token"]

    retire(indexing["admin"], indexing["tenants"][0], other)
    assert process_rebuild(indexing["worker"], current) == "superseded"
    assert rebuild_row(indexing, other)["status"] == "superseded"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("authority", "AUTHORITY_FENCE_CHANGED"),
        ("scope_epoch", "AUTHORITY_FENCE_CHANGED"),
        ("remove", "AUTHORITY_SCOPE_MISSING"),
    ],
)
def test_scope_fence_change_or_removal_supersedes(indexing, change, error):
    generation, _ = managed_generation(indexing)
    with indexing["admin"].begin() as connection:
        if change == "authority":
            connection.execute(
                text("""UPDATE platform.ownership_scope SET authority_generation=2
                  WHERE tenant_id=:tenant"""),
                {"tenant": indexing["tenants"][0]},
            )
        elif change == "scope_epoch":
            connection.execute(
                text("""UPDATE platform.ownership_scope SET scope_epoch=2
                  WHERE tenant_id=:tenant"""),
                {"tenant": indexing["tenants"][0]},
            )
        else:
            connection.execute(
                text("DELETE FROM platform.ownership_scope WHERE tenant_id=:tenant"),
                {"tenant": indexing["tenants"][0]},
            )
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "superseded"
    assert rebuild_row(indexing, generation)["last_error_code"] == error


def test_multi_tenant_overlapping_item_ids_are_isolated(indexing):
    shared = uuid4()
    first, _ = managed_generation(indexing, identifier=shared)
    second, _ = managed_generation(indexing, tenant_index=1, identifier=shared)
    assert first == second
    assert process_rebuild(indexing["worker"], take_rebuild(indexing, 0)) == "pending"
    assert process_rebuild(indexing["worker"], take_rebuild(indexing, 1)) == "pending"
    with indexing["admin"].connect() as connection:
        counts = dict(
            connection.execute(
                text("""SELECT tenant_id,count(*) FROM platform.generation_rebuild
                  WHERE generation_id=:generation GROUP BY tenant_id"""),
                {"generation": shared},
            ).all()
        )
    assert counts == {indexing["tenants"][0]: 1, indexing["tenants"][1]: 1}
