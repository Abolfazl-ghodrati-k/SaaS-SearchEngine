"""Whole-scope authority, duplicate commits and stale snapshot races."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_snapshot import auth, item
from test_snapshot import snapshot_setup as snapshot_setup
from test_snapshot_apply import ready, rows

from search_platform.snapshot.atomic import publish
from search_platform.tenancy.authentication import verify_bearer


def commit(fixture, snapshot="snapshot-1", index=0):
    return fixture["client"].post(
        f"/v1/snapshots/{snapshot}/publication", headers=auth(fixture, index)
    )


def test_whole_scope_replacement_updates_adds_removes_and_publishes(snapshot_setup):
    f = snapshot_setup
    assert post(f, body(entity={"type": "item", "id": "old"})).status_code == 202
    assert post(f, body(event_id="keep", entity={"type": "item", "id": "keep"})).status_code == 202
    ready(f, [item("keep", "new title"), item("new")])
    assert [r["metadata"]["title"] for r in rows(f)] == ["A canonical item", "A canonical item"]
    result = commit(f)
    assert result.status_code == 200, result.text
    assert result.json()["published_count"] == 2
    state = {r["item_id"]: r for r in rows(f)}
    assert state["keep"]["metadata"] == {"title": "new title"}
    assert state["old"]["lifecycle"] == "tombstoned"
    assert state["new"]["lifecycle"] == state["keep"]["lifecycle"] == "active"
    assert {r["scope_epoch"] for r in state.values()} == {2}
    assert commit(f).json()["duplicate"]
    assert commit(f, index=1).status_code == 404


def test_snapshot_admission_counts_distinct_scope_identities(snapshot_setup, monkeypatch):
    from search_platform.snapshot import atomic

    monkeypatch.setattr(atomic, "LIMIT", 2)
    f = snapshot_setup
    ready(f, [item("a"), item("b")], "first")
    assert commit(f, "first").status_code == 200
    ready(f, [item("a", "changed"), item("b")], "same")
    assert commit(f, "same").status_code == 200
    before = [dict(row) for row in rows(f)]
    ready(f, [item("c"), item("d")], "too-many")
    rejected = commit(f, "too-many")
    assert (
        rejected.status_code == 413 and rejected.json()["error"]["code"] == "SNAPSHOT_SCOPE_LIMIT"
    )
    assert [dict(row) for row in rows(f)] == before


def test_empty_scope_and_competing_replacements_have_one_winner(snapshot_setup):
    f = snapshot_setup
    assert post(f).status_code == 202
    ready(f, [], "first")
    ready(f, [item("new")], "second")
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda s: commit(f, s), ["first", "second"]))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert len([r for r in rows(f) if r["lifecycle"] == "active"]) in (0, 1)


def test_live_mutation_wins_before_snapshot_and_old_epoch_loses_after(snapshot_setup):
    f = snapshot_setup
    ready(f, [item("snapshot")])
    assert post(f).status_code == 202
    assert commit(f).status_code == 409
    ready(f, [item("fresh")], "fresh")
    assert commit(f, "fresh").status_code == 200
    assert post(f, body(event_id="late", entity={"type": "item", "id": "late"})).status_code == 409


def test_fault_before_authority_commit_keeps_entire_old_scope(snapshot_setup):
    f = snapshot_setup
    assert post(f).status_code == 202
    ready(f, [item("new")])
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    before = [dict(r) for r in rows(f)]

    def crash(point):
        if point == "before_authority_commit":
            raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError):
        publish(f["runtime"], claims, "snapshot-1", checkpoint=crash)
    assert [dict(r) for r in rows(f)] == before
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.snapshot_publication WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
    assert commit(f).status_code == 200


@pytest.mark.parametrize("point", ["before_authority_commit", "after_authority_commit"])
def test_real_process_kill_preserves_atomic_authority_and_exact_retry(snapshot_setup, point):
    from rich_crash_support import kill_at

    f = snapshot_setup
    assert post(f).status_code == 202
    ready(f, [item("new")])
    kill_at(f, "snapshot", point)
    state = {r["item_id"]: r["lifecycle"] for r in rows(f)}
    if point == "before_authority_commit":
        assert state == {"same-item": "unpublished"}
    else:
        assert state == {"same-item": "tombstoned", "new": "active"}
    result = commit(f)
    assert result.status_code == 200, result.text
    assert result.json()["duplicate"] == (point == "after_authority_commit")


def test_rich_scope_atomic_publication_tracks_references_and_rejects_batch_apply(snapshot_setup):
    from test_rich_catalog import drain_fanout, ref, send, visible

    f = snapshot_setup
    parent = visible(f, "brand", "brand", send(f).json())
    row = item("rich")
    row["payload"]["catalog"] = {"brand": ref(parent)}
    from search_platform.contracts.acceptance import ItemMetadata

    row["payload"] = ItemMetadata.model_validate(row["payload"]).model_dump(mode="json")
    ready(f, [row])
    request = f["client"].post("/v1/snapshots/snapshot-1/apply", headers=auth(f))
    assert (
        request.status_code == 409
        and request.json()["error"]["code"] == "ATOMIC_PUBLICATION_REQUIRED"
    ), request.text
    assert commit(f).status_code == 200
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT count(*) FROM platform.catalog_edge WHERE tenant_id=:t AND child_type='item' AND child_id='rich' AND parent_type='brand'"
                ),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 1
        )
    changed = send(
        f,
        operation="replace",
        incarnation=parent["incarnation"],
        expected_head_revision=2,
        payload={"type": "brand", "name": "changed"},
        scope_epoch=2,
    )
    assert changed.status_code == 202, changed.text
    from os import environ

    from sqlalchemy import create_engine

    worker = create_engine(environ["TEST_WORKER_URL"])
    try:
        drain_fanout(f, worker)
    finally:
        worker.dispose()
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT count(*) FROM platform.outbox WHERE tenant_id=:t AND item_id='rich' AND catalog_fanout_id IS NOT NULL"
                ),
                {"t": f["tenants"][0]},
            ).scalar_one()
            > 0
        )
