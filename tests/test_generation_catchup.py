from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_generation_rebuild import due_rebuild, managed_generation, take_rebuild
from test_indexing import indexing as indexing_fixture
from test_mutation_lifecycle import mutation
from test_projection import claim as projection_claim
from test_projection import finish
from test_projection import projection as projection_fixture

from search_platform.indexing.catchup import claim as claim_catchup
from search_platform.indexing.catchup import process as process_catchup
from search_platform.indexing.generations import activate
from search_platform.indexing.rebuild import process as process_rebuild
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.projection.store import LeaseLost, claim_work, complete_work, read_snapshot

setup = setup_fixture
projection = projection_fixture
indexing = indexing_fixture


def _headers(fixture, index=0):
    return {"Authorization": f"Bearer {fixture['tokens'][index]}"}


def _due(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.generation_catchup SET next_attempt_at=clock_timestamp() "
                "WHERE tenant_id=:tenant"
            ),
            {"tenant": fixture["tenants"][0]},
        )


def _take(fixture, worker="catchup-test"):
    result = claim_catchup(fixture["worker"], fixture["tenants"][0], worker)
    assert result is not None
    return result


def _row(fixture, generation):
    with fixture["admin"].connect() as connection:
        return (
            connection.execute(
                text("""SELECT * FROM platform.generation_catchup
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": fixture["tenants"][0], "generation": generation},
            )
            .mappings()
            .one()
        )


def _request(fixture, generation):
    return fixture["client"].post(
        f"/v1/generations/{generation}/catch-up", headers=_headers(fixture)
    )


def _finish_catchup(fixture, generation, limit=20):
    for _ in range(limit):
        row = _row(fixture, generation)
        if row["status"] in ("caught_up", "superseded", "failed"):
            return row
        _due(fixture)
        process_catchup(fixture["worker"], _take(fixture))
        while work := claim_index(fixture["worker"], fixture["tenants"][0], "catchup-index"):
            assert process_index(fixture["worker"], fixture["adapter"], work)
    raise AssertionError("catch-up did not reach a terminal state")


def _baseline(fixture):
    accepted = post(fixture)
    assert accepted.status_code == 202
    finish(fixture, projection_claim(fixture))
    generation, _ = managed_generation(fixture)
    assert process_rebuild(fixture["worker"], take_rebuild(fixture)) == "pending"
    due_rebuild(fixture)
    assert process_rebuild(fixture["worker"], take_rebuild(fixture)) == "pending"
    work = claim_index(fixture["worker"], fixture["tenants"][0], "baseline-index")
    assert work is not None and process_index(fixture["worker"], fixture["adapter"], work)
    due_rebuild(fixture)
    assert process_rebuild(fixture["worker"], take_rebuild(fixture)) == "rebuilt"
    return generation, accepted.json()


def test_noop_catchup_is_idempotent_and_activation_remains_blocked(indexing):
    generation, _ = _baseline(indexing)
    response = indexing["client"].post(
        f"/v1/generations/{generation}/catch-up", headers=_headers(indexing)
    )
    assert response.status_code == 202, response.text
    duplicate = indexing["client"].post(
        f"/v1/generations/{generation}/catch-up", headers=_headers(indexing)
    )
    assert duplicate.status_code == 200 and duplicate.json()["duplicate"] is True
    assert process_catchup(indexing["worker"], _take(indexing)) == "caught_up"
    status = indexing["client"].get(
        f"/v1/generations/{generation}/catch-up", headers=_headers(indexing)
    )
    assert status.status_code == 200
    assert status.json()["status"] == "caught_up" and status.json()["pass_count"] == 0
    try:
        activate(indexing["admin"], indexing["tenants"][0], generation)
    except ValueError as error:
        assert str(error) == "Generation validation is not implemented"
    else:
        raise AssertionError("activation unexpectedly succeeded without validation")


def test_changed_scope_rescans_drains_and_converges(indexing):
    generation, accepted = _baseline(indexing)
    changed = indexing["client"].post(
        "/v1/canonical/mutations",
        json=mutation("patch", accepted, event="catchup-patch", title="Caught up"),
        headers=_headers(indexing),
    )
    assert changed.status_code == 202, changed.text
    finish(indexing, projection_claim(indexing))
    response = indexing["client"].post(
        f"/v1/generations/{generation}/catch-up", headers=_headers(indexing)
    )
    assert response.status_code == 202, response.text

    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    _due(indexing)
    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    work = claim_index(indexing["worker"], indexing["tenants"][0], "catchup-index")
    assert work is not None and work["projection_revision"] == 2
    assert process_index(indexing["worker"], indexing["adapter"], work)
    _due(indexing)
    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    _due(indexing)
    assert process_catchup(indexing["worker"], _take(indexing)) == "caught_up"

    status = (
        indexing["client"]
        .get(f"/v1/generations/{generation}/catch-up", headers=_headers(indexing))
        .json()
    )
    assert status["status"] == "caught_up" and status["pass_count"] == 1
    assert status["processed_count"] == 1
    with indexing["admin"].connect() as connection:
        requirement = connection.execute(
            text("""SELECT required_projection_revision FROM platform.generation_rebuild_item
              WHERE tenant_id=:tenant AND generation_id=:generation AND item_id='same-item'"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        ).scalar_one()
    assert requirement == 2


def test_catchup_auth_and_baseline_gate(indexing):
    generation, _ = managed_generation(indexing)
    assert (
        indexing["client"]
        .post(f"/v1/generations/{generation}/catch-up", headers=_headers(indexing))
        .status_code
        == 409
    )
    assert indexing["client"].get(f"/v1/generations/{generation}/catch-up").status_code == 401
    assert (
        indexing["client"]
        .post(
            f"/v1/generations/{generation}/catch-up",
            headers={"Authorization": f"Bearer {indexing['other']}"},
        )
        .status_code
        == 403
    )


def test_mutation_during_scan_requires_a_second_pass(indexing):
    generation, accepted = _baseline(indexing)
    second = indexing["client"].post(
        "/v1/canonical/mutations",
        json=mutation("patch", accepted, event="scan-second", title="Second"),
        headers=_headers(indexing),
    )
    assert second.status_code == 202
    finish(indexing, projection_claim(indexing))
    assert _request(indexing, generation).status_code == 202
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_catchup SET batch_size=1
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        )
    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    _due(indexing)
    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    assert _row(indexing, generation)["cursor_item_id"] == "same-item"

    third = indexing["client"].post(
        "/v1/canonical/mutations",
        json=mutation("patch", second.json(), event="scan-third", title="Third"),
        headers=_headers(indexing),
    )
    assert third.status_code == 202
    finish(indexing, projection_claim(indexing))
    result = _finish_catchup(indexing, generation)
    assert result["status"] == "caught_up" and result["pass_count"] == 2
    assert result["processed_count"] == 2
    progress = indexing["adapter"].get(generation, indexing["tenants"][0], "same-item")
    assert progress is not None and progress["_source"]["projection_revision"] == 3


def test_mutation_during_drain_and_repeated_request_reconverge(indexing):
    generation, accepted = _baseline(indexing)
    second = indexing["client"].post(
        "/v1/canonical/mutations",
        json=mutation("patch", accepted, event="drain-second", title="Second"),
        headers=_headers(indexing),
    )
    finish(indexing, projection_claim(indexing))
    assert _request(indexing, generation).status_code == 202
    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    _due(indexing)
    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    assert _row(indexing, generation)["phase"] == "drain"

    third = indexing["client"].post(
        "/v1/canonical/mutations",
        json=mutation("patch", second.json(), event="drain-third", title="Third"),
        headers=_headers(indexing),
    )
    finish(indexing, projection_claim(indexing))
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.index_work
              SET next_attempt_at=clock_timestamp()+interval '1 hour'
              WHERE tenant_id=:tenant AND generation_id=:generation
                AND projection_revision=2"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        )
    newer = claim_index(indexing["worker"], indexing["tenants"][0], "newer-ordinary-work")
    assert newer is not None and newer["projection_revision"] == 3
    assert process_index(indexing["worker"], indexing["adapter"], newer)
    assert _finish_catchup(indexing, generation)["pass_count"] == 2

    fourth = indexing["client"].post(
        "/v1/canonical/mutations",
        json=mutation("patch", third.json(), event="after-caught", title="Fourth"),
        headers=_headers(indexing),
    )
    assert fourth.status_code == 202
    finish(indexing, projection_claim(indexing))
    reopened = _request(indexing, generation)
    assert reopened.status_code == 200 and reopened.json()["status"] == "pending"
    assert _finish_catchup(indexing, generation)["pass_count"] == 3
    unchanged = _request(indexing, generation)
    assert unchanged.status_code == 200 and unchanged.json()["status"] == "caught_up"


@pytest.mark.parametrize("change", ["publication", "tombstone", "recreation", "new_item"])
def test_post_baseline_canonical_lifecycle_changes_converge(indexing, change):
    generation, accepted = _baseline(indexing)
    if change == "publication":
        response = indexing["client"].post(
            "/v1/publications",
            json={
                "schema_version": "1.0",
                "publication_id": "catchup-publication",
                "authority_generation": 1,
                "scope_epoch": 1,
                "scope": {"scope_id": "items", "item_ids": ["same-item"]},
            },
            headers=_headers(indexing),
        )
        expected_item = "same-item"
    elif change == "tombstone":
        response = indexing["client"].post(
            "/v1/canonical/mutations",
            json=mutation("delete", accepted, event="catchup-delete"),
            headers=_headers(indexing),
        )
        expected_item = "same-item"
    elif change == "recreation":
        deleted = indexing["client"].post(
            "/v1/canonical/mutations",
            json=mutation("delete", accepted, event="catchup-delete"),
            headers=_headers(indexing),
        )
        finish(indexing, projection_claim(indexing))
        response = indexing["client"].post(
            "/v1/canonical/mutations",
            json=mutation("recreate", deleted.json(), event="catchup-recreate", title="Recreated"),
            headers=_headers(indexing),
        )
        expected_item = "same-item"
    else:
        response = indexing["client"].post(
            "/v1/canonical/mutations",
            json=body(event_id="catchup-new", entity={"type": "item", "id": "new-item"}),
            headers=_headers(indexing),
        )
        expected_item = "new-item"
    assert response.status_code == 202, response.text
    finish(indexing, projection_claim(indexing))
    assert _request(indexing, generation).status_code == 202
    result = _finish_catchup(indexing, generation)
    assert result["status"] == "caught_up"
    with indexing["admin"].connect() as connection:
        required = connection.execute(
            text("""SELECT required_incarnation FROM platform.generation_rebuild_item
              WHERE tenant_id=:tenant AND generation_id=:generation AND item_id=:item"""),
            {
                "tenant": indexing["tenants"][0],
                "generation": generation,
                "item": expected_item,
            },
        ).scalar_one()
    if change == "recreation":
        assert required == UUID(response.json()["entity"]["incarnation"])


def test_stale_materialization_retries_without_advancing_cursor(indexing):
    generation, accepted = _baseline(indexing)
    changed = indexing["client"].post(
        "/v1/canonical/mutations",
        json=mutation("patch", accepted, event="stale-catchup", title="Stale"),
        headers=_headers(indexing),
    )
    assert changed.status_code == 202
    assert _request(indexing, generation).status_code == 202
    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    _due(indexing)
    assert process_catchup(indexing["worker"], _take(indexing)) == "retry_wait"
    waiting = _row(indexing, generation)
    assert waiting["cursor_item_id"] == "" and waiting["processed_count"] == 0
    assert waiting["last_error_code"] == "MATERIALIZATION_NOT_CURRENT"
    finish(indexing, projection_claim(indexing))
    assert _finish_catchup(indexing, generation)["status"] == "caught_up"


def test_opensearch_retry_and_quarantine_never_false_caught_up(indexing, monkeypatch):
    generation, accepted = _baseline(indexing)
    changed = indexing["client"].post(
        "/v1/canonical/mutations",
        json=mutation("patch", accepted, event="outage-catchup", title="Outage"),
        headers=_headers(indexing),
    )
    assert changed.status_code == 202
    finish(indexing, projection_claim(indexing))
    _request(indexing, generation)
    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    _due(indexing)
    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    work = claim_index(indexing["worker"], indexing["tenants"][0], "outage")
    assert work is not None
    original_ready = indexing["adapter"].ready

    def unavailable():
        raise EngineFailure("ENGINE_UNAVAILABLE")

    monkeypatch.setattr(indexing["adapter"], "ready", unavailable)
    assert not process_index(indexing["worker"], indexing["adapter"], work)
    _due(indexing)
    assert process_catchup(indexing["worker"], _take(indexing)) == "pending"
    assert _row(indexing, generation)["status"] != "caught_up"
    monkeypatch.setattr(indexing["adapter"], "ready", original_ready)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.index_work SET state='quarantined',last_error_code='TEST'
              WHERE tenant_id=:tenant AND generation_id=:generation
                AND projection_revision=2"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        )
    _due(indexing)
    assert process_catchup(indexing["worker"], _take(indexing)) == "failed"
    assert _row(indexing, generation)["last_error_code"] == "CATCHUP_INDEX_FAILED"


def test_expired_lease_reclaim_rejects_stale_owner(indexing):
    generation, _ = _baseline(indexing)
    _request(indexing, generation)
    stale = _take(indexing, "stale")
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_catchup
              SET lease_until=clock_timestamp()-interval '1 second'
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        )
    current = _take(indexing, "current")
    with pytest.raises(LeaseLost):
        process_catchup(indexing["worker"], stale)
    assert _row(indexing, generation)["lease_token"] == current["lease_token"]
    assert process_catchup(indexing["worker"], current) == "caught_up"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("authority", "AUTHORITY_FENCE_CHANGED"),
        ("scope_epoch", "AUTHORITY_FENCE_CHANGED"),
        ("placement", "PLACEMENT_FENCE_CHANGED"),
        ("source", "CONTROLLER_AUTHORITY_LOST"),
        ("remove", "CONTROLLER_AUTHORITY_LOST"),
    ],
)
def test_incompatible_fence_or_topology_change_supersedes(indexing, change, code):
    if change == "remove":
        generation, _ = managed_generation(indexing)
        assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"
        due_rebuild(indexing)
        assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "rebuilt"
    else:
        generation, _ = _baseline(indexing)
    _request(indexing, generation)
    with indexing["admin"].begin() as connection:
        if change == "authority":
            statement = (
                "UPDATE platform.ownership_scope SET authority_generation=2 WHERE tenant_id=:tenant"
            )
        elif change == "scope_epoch":
            statement = "UPDATE platform.ownership_scope SET scope_epoch=2 WHERE tenant_id=:tenant"
        elif change == "placement":
            statement = "UPDATE platform.tenant SET placement_epoch=2 WHERE tenant_id=:tenant"
        elif change == "source":
            statement = (
                "UPDATE platform.ownership_scope SET source_id='other' WHERE tenant_id=:tenant"
            )
        else:
            statement = "DELETE FROM platform.ownership_scope WHERE tenant_id=:tenant"
        connection.execute(text(statement), {"tenant": indexing["tenants"][0]})
    assert process_catchup(indexing["worker"], _take(indexing)) == "superseded"
    assert _row(indexing, generation)["last_error_code"] == code


def test_overlapping_generation_and_item_ids_remain_tenant_isolated(indexing):
    generation = uuid4()
    for tenant_index in (0, 1):
        tenant = indexing["tenants"][tenant_index]
        accepted = post(
            indexing,
            body(event_id=f"shared-{tenant_index}"),
            token=indexing["tokens"][tenant_index],
        )
        assert accepted.status_code == 202
        projection = claim_work(indexing["worker"], tenant, f"projection-{tenant_index}")
        assert projection is not None
        complete_work(indexing["worker"], projection, read_snapshot(indexing["worker"], projection))
        managed_generation(indexing, tenant_index=tenant_index, identifier=generation)
        rebuild = take_rebuild(indexing, tenant_index)
        assert process_rebuild(indexing["worker"], rebuild) == "pending"
        index = claim_index(indexing["worker"], tenant, f"index-{tenant_index}")
        assert index is not None and process_index(indexing["worker"], indexing["adapter"], index)
        due_rebuild(indexing, tenant_index)
        assert (
            process_rebuild(indexing["worker"], take_rebuild(indexing, tenant_index)) == "rebuilt"
        )
        response = indexing["client"].post(
            f"/v1/generations/{generation}/catch-up", headers=_headers(indexing, tenant_index)
        )
        assert response.status_code == 202
        catchup = claim_catchup(indexing["worker"], tenant, f"catchup-{tenant_index}")
        assert catchup is not None and process_catchup(indexing["worker"], catchup) == "caught_up"

    with indexing["admin"].connect() as connection:
        rows = connection.execute(
            text("""SELECT tenant_id,status FROM platform.generation_catchup
              WHERE generation_id=:generation ORDER BY tenant_id"""),
            {"generation": generation},
        ).all()
    assert len(rows) == 2 and all(row.status == "caught_up" for row in rows)
