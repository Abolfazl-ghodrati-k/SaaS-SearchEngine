import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_snapshot import (
    auth,
    checkpoint,
    complete,
    create,
    expected,
    item,
    put,
)
from test_snapshot import (
    snapshot_setup as snapshot_setup_fixture,
)

from search_platform.snapshot.apply import claim_apply, process_batch

snapshot_setup = snapshot_setup_fixture
setup = setup_fixture


@pytest.fixture
def apply_setup(snapshot_setup):
    worker = create_engine(os.environ["TEST_WORKER_URL"])
    snapshot_setup["worker"] = worker
    yield snapshot_setup
    worker.dispose()


def ready(fixture, items, snapshot="snapshot-1"):
    checkpoint = (
        fixture["client"].get("/v1/canonical/scopes/items/checkpoint", headers=auth(fixture)).json()
    )
    create(
        fixture,
        {
            "schema_version": "1.0",
            "snapshot_id": snapshot,
            "scope_id": "items",
            "authority_generation": checkpoint["authority_generation"],
            "scope_epoch": checkpoint["scope_epoch"],
            "expected_mutation_revision": checkpoint["mutation_revision"],
        },
    )
    for number, value in enumerate(items):
        assert put(fixture, number, [value], snapshot=snapshot).status_code == 202
    assert (
        complete(fixture, len(items), len(items), expected(items), snapshot=snapshot).status_code
        == 202
    )


def request(fixture, snapshot="snapshot-1", token_index=0):
    return fixture["client"].post(
        f"/v1/snapshots/{snapshot}/apply", headers=auth(fixture, token_index)
    )


def drain(fixture, maximum=30):
    for _ in range(maximum):
        claim = claim_apply(fixture["worker"], fixture["tenants"][0], "test-worker", 30)
        if claim is None:
            break
        process_batch(fixture["worker"], claim)


def rows(fixture):
    with fixture["admin"].connect() as connection:
        return (
            connection.execute(
                text(
                    "SELECT * FROM platform.canonical_item WHERE tenant_id=:tenant ORDER BY item_id"
                ),
                {"tenant": fixture["tenants"][0]},
            )
            .mappings()
            .all()
        )


def lifecycle_mutation(operation, accepted, event_id, title=None):
    value = body(
        event_id=event_id,
        operation=operation,
        incarnation=accepted["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": accepted["result"]["head_revision"],
            "expected_domain_revision": accepted["result"]["domain_revision"],
        },
    )
    if operation == "delete":
        value.pop("payload")
    else:
        value["payload"] = {"title": title}
    return value


def test_fresh_empty_snapshot_deletes_one_unpublished_item_and_apply_retry_is_exact(apply_setup):
    assert post(apply_setup).status_code == 202
    ready(apply_setup, [])
    accepted = request(apply_setup)
    assert accepted.status_code == 202
    drain(apply_setup)

    completed = request(apply_setup)
    assert completed.status_code == 200
    assert completed.json()["duplicate"] is True
    assert completed.json()["status"] == "applied"
    assert completed.json()["deleted_count"] == 1
    state = rows(apply_setup)[0]
    assert state["lifecycle"] == "tombstoned"
    assert state["metadata"] == {}


def test_fresh_empty_snapshot_uses_canonical_absence_for_active_item(apply_setup):
    created = post(apply_setup).json()
    visible = body(
        event_id="activate-before-empty",
        domain="lifecycle",
        operation="set_visibility",
        incarnation=created["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": 1,
            "expected_domain_revision": 1,
        },
        payload={"active": True},
    )
    assert post(apply_setup, visible).status_code == 202
    ready(apply_setup, [])
    assert request(apply_setup).status_code == 202
    drain(apply_setup)
    state = rows(apply_setup)[0]
    assert state["lifecycle"] == "tombstoned"
    assert state["metadata"] == {}


def test_empty_snapshot_deletes_many_items_in_bounded_batches(apply_setup):
    for number in range(5):
        assert (
            post(
                apply_setup,
                body(
                    entity={"type": "item", "id": f"absent-{number}"},
                    event_id=f"create-absent-{number}",
                ),
            ).status_code
            == 202
        )
    ready(apply_setup, [])
    assert request(apply_setup).status_code == 202
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.snapshot_apply SET batch_size=2 WHERE tenant_id=:tenant"),
            {"tenant": apply_setup["tenants"][0]},
        )

    first = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "empty-first", 30)
    assert first is not None and process_batch(apply_setup["worker"], first) == "pending"
    status = request(apply_setup).json()
    assert status["phase"] == "deletes" and status["deleted_count"] == 0

    second = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "empty-second", 30)
    assert second is not None and process_batch(apply_setup["worker"], second) == "pending"
    status = request(apply_setup).json()
    assert status["deleted_count"] == 2
    assert status["cursor_item_id"] == "absent-1"

    drain(apply_setup)
    status = request(apply_setup).json()
    assert status["status"] == "applied"
    assert status["deleted_count"] == 5
    assert status["batches_completed"] == 5
    assert all(row["lifecycle"] == "tombstoned" for row in rows(apply_setup))


def test_empty_absence_batch_crash_rolls_back_and_expired_lease_is_reclaimed(apply_setup):
    for number in range(2):
        assert (
            post(
                apply_setup,
                body(
                    entity={"type": "item", "id": f"recover-{number}"},
                    event_id=f"recover-create-{number}",
                ),
            ).status_code
            == 202
        )
    ready(apply_setup, [])
    request(apply_setup)
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.snapshot_apply SET batch_size=1 WHERE tenant_id=:tenant"),
            {"tenant": apply_setup["tenants"][0]},
        )
    phase = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "phase", 30)
    assert phase is not None and process_batch(apply_setup["worker"], phase) == "pending"
    dead = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "dead", 30)
    assert dead is not None
    with pytest.raises(RuntimeError):
        process_batch(
            apply_setup["worker"],
            dead,
            checkpoint=lambda point: (_ for _ in ()).throw(RuntimeError(point)),
        )
    assert all(row["lifecycle"] == "unpublished" for row in rows(apply_setup))
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.snapshot_apply
            SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"""),
            {"tenant": apply_setup["tenants"][0]},
        )
    recovered = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "recovered", 30)
    assert recovered is not None and process_batch(apply_setup["worker"], recovered) == "pending"
    drain(apply_setup)
    status = request(apply_setup).json()
    assert status["status"] == "applied" and status["deleted_count"] == 2
    assert all(row["head_revision"] == 2 for row in rows(apply_setup))


def test_stale_empty_snapshot_cannot_delete_new_item(apply_setup):
    ready(apply_setup, [])
    assert post(apply_setup).status_code == 202
    status = request(apply_setup).json()
    assert status["status"] == "superseded"
    assert status["failure_reason"] == "mutation_revision_changed"
    assert rows(apply_setup)[0]["lifecycle"] == "unpublished"


def test_stale_empty_snapshot_cannot_delete_updated_item(apply_setup):
    created = post(apply_setup).json()
    ready(apply_setup, [])
    replacement = lifecycle_mutation("replace", created, "newer-empty-update", "newer")
    assert post(apply_setup, replacement).status_code == 202
    status = request(apply_setup).json()
    assert status["status"] == "superseded"
    assert status["failure_reason"] == "mutation_revision_changed"
    state = rows(apply_setup)[0]
    assert state["lifecycle"] == "unpublished" and state["metadata"] == {"title": "newer"}


@pytest.mark.parametrize("column", ["authority_generation", "scope_epoch"])
def test_empty_snapshot_apply_obeys_authority_and_scope_fences(apply_setup, column):
    assert post(apply_setup).status_code == 202
    ready(apply_setup, [])
    assert request(apply_setup).status_code == 202
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text(
                f"UPDATE platform.ownership_scope SET {column}={column}+1 WHERE tenant_id=:tenant"
            ),
            {"tenant": apply_setup["tenants"][0]},
        )
    claim = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "empty-fence", 30)
    assert claim is not None and process_batch(apply_setup["worker"], claim) == "superseded"
    assert rows(apply_setup)[0]["lifecycle"] == "unpublished"


def test_stale_empty_snapshot_cannot_corrupt_recreated_incarnation(apply_setup):
    created = post(apply_setup).json()
    ready(apply_setup, [])
    deleted = post(apply_setup, lifecycle_mutation("delete", created, "delete-after-empty")).json()
    recreated = post(
        apply_setup,
        lifecycle_mutation("recreate", deleted, "recreate-after-empty", "recreated"),
    )
    assert recreated.status_code == 202
    assert request(apply_setup).json()["status"] == "superseded"
    state = rows(apply_setup)[0]
    assert state["incarnation_generation"] == 2
    assert state["lifecycle"] == "unpublished"
    assert state["metadata"] == {"title": "recreated"}


def test_empty_snapshot_apply_is_tenant_isolated_for_overlapping_scope_and_item_ids(apply_setup):
    assert post(apply_setup, body(event_id="tenant-a-overlap")).status_code == 202
    assert (
        post(
            apply_setup,
            body(event_id="tenant-b-overlap"),
            token=apply_setup["tokens"][1],
        ).status_code
        == 202
    )
    ready(apply_setup, [])
    assert request(apply_setup).status_code == 202
    drain(apply_setup)
    with apply_setup["admin"].connect() as connection:
        states = dict(
            connection.execute(
                text("""SELECT tenant_id,lifecycle FROM platform.canonical_item
                WHERE tenant_id IN (:a,:b) AND item_id='same-item'"""),
                {"a": apply_setup["tenants"][0], "b": apply_setup["tenants"][1]},
            ).all()
        )
    assert states == {
        apply_setup["tenants"][0]: "tombstoned",
        apply_setup["tenants"][1]: "unpublished",
    }


def test_diff_create_update_unchanged_delete_and_projection_work(apply_setup):
    created = post(
        apply_setup,
        body(entity={"type": "item", "id": "update"}, event_id="u", payload={"title": "old"}),
    ).json()
    post(
        apply_setup,
        body(entity={"type": "item", "id": "same"}, event_id="s", payload={"title": "same"}),
    )
    post(
        apply_setup,
        body(entity={"type": "item", "id": "remove"}, event_id="d", payload={"title": "remove"}),
    )
    before_outbox = 3
    desired = [item("create", "new"), item("same", "same"), item("update", "new")]
    ready(apply_setup, desired)
    accepted = request(apply_setup)
    assert accepted.status_code == 202, accepted.text
    drain(apply_setup)
    status = (
        apply_setup["client"]
        .get("/v1/snapshots/snapshot-1/apply", headers=auth(apply_setup))
        .json()
    )
    assert status["status"] == "applied"
    assert {
        key: status[f"{key}_count"]
        for key in ("created", "updated", "unchanged", "deleted", "recreated")
    } == {"created": 1, "updated": 1, "unchanged": 1, "deleted": 1, "recreated": 0}
    state = {row["item_id"]: row for row in rows(apply_setup)}
    assert state["create"]["lifecycle"] == "unpublished"
    assert state["update"]["head_revision"] == created["result"]["head_revision"] + 1
    assert state["same"]["head_revision"] == 1
    assert state["remove"]["lifecycle"] == "tombstoned"
    with apply_setup["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.outbox WHERE tenant_id=:tenant"),
                {"tenant": apply_setup["tenants"][0]},
            ).scalar_one()
            == before_outbox + 3
        )


def test_snapshot_metadata_update_preserves_explicit_unpublished_lifecycle(apply_setup):
    created = post(
        apply_setup,
        body(entity={"type": "item", "id": "hidden"}, event_id="hidden", payload={"title": "old"}),
    ).json()
    active = body(
        entity={"type": "item", "id": "hidden"},
        event_id="active",
        domain="lifecycle",
        operation="set_visibility",
        incarnation=created["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": 1,
            "expected_domain_revision": 1,
        },
        payload={"active": True},
    )
    activated = post(apply_setup, active).json()
    hidden = {
        **active,
        "event_id": "explicit-unpublish",
        "payload": {"active": False},
        "ordering": {
            "mode": "platform_cas",
            "expected_head_revision": activated["result"]["head_revision"],
            "expected_domain_revision": activated["result"]["domain_revision"],
        },
    }
    assert post(apply_setup, hidden).status_code == 202

    ready(apply_setup, [item("hidden", "snapshot metadata")])
    assert request(apply_setup).status_code == 202
    drain(apply_setup)
    state = rows(apply_setup)[0]
    assert state["lifecycle"] == "unpublished"
    assert str(state["incarnation"]) == created["entity"]["incarnation"]
    assert state["metadata"] == {"title": "snapshot metadata"}


def test_tombstone_recreate_and_exact_apply_retry(apply_setup):
    created = post(apply_setup, body(entity={"type": "item", "id": "again"}, event_id="a")).json()
    deleted = body(
        entity={"type": "item", "id": "again"},
        event_id="del",
        operation="delete",
        incarnation=created["entity"]["incarnation"],
        payload=None,
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": 1,
            "expected_domain_revision": 1,
        },
    )
    deleted.pop("payload")
    assert post(apply_setup, deleted).status_code == 202
    ready(apply_setup, [item("again", "returned")])
    assert request(apply_setup).status_code == 202
    drain(apply_setup)
    retry = request(apply_setup)
    assert retry.status_code == 200 and retry.json()["duplicate"] is True
    state = rows(apply_setup)[0]
    assert state["lifecycle"] == "unpublished" and state["incarnation_generation"] == 2
    assert state["head_revision"] == 3
    assert retry.json()["recreated_count"] == 1


def test_multibatch_cursor_resume_and_committed_batch_not_repeated(apply_setup):
    desired = [item(f"item-{number:03}") for number in range(7)]
    ready(apply_setup, desired)
    request(apply_setup)
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.snapshot_apply SET batch_size=2 WHERE tenant_id=:tenant"),
            {"tenant": apply_setup["tenants"][0]},
        )
    first = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "one", 30)
    assert first is not None and process_batch(apply_setup["worker"], first) == "pending"
    status = (
        apply_setup["client"]
        .get("/v1/snapshots/snapshot-1/apply", headers=auth(apply_setup))
        .json()
    )
    assert status["cursor_item_id"] == "item-001" and status["created_count"] == 2
    drain(apply_setup)
    final = (
        apply_setup["client"]
        .get("/v1/snapshots/snapshot-1/apply", headers=auth(apply_setup))
        .json()
    )
    assert final["status"] == "applied" and final["created_count"] == 7
    assert len(rows(apply_setup)) == 7


def test_expired_lease_is_reclaimed_and_uncommitted_batch_has_no_effect(apply_setup):
    ready(apply_setup, [item("recover")])
    request(apply_setup)
    old = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "dead", 1)
    assert old is not None
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.snapshot_apply SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": apply_setup["tenants"][0]},
        )
    recovered = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "recovery", 30)
    assert recovered is not None
    process_batch(apply_setup["worker"], recovered)
    drain(apply_setup)
    assert len(rows(apply_setup)) == 1


def test_two_workers_claim_once_and_failure_before_commit_rolls_back(apply_setup):
    ready(apply_setup, [item("atomic")])
    request(apply_setup)
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(
            pool.map(
                lambda worker: claim_apply(
                    apply_setup["worker"], apply_setup["tenants"][0], worker, 30
                ),
                ("worker-a", "worker-b"),
            )
        )
    assert sum(claim is not None for claim in claims) == 1
    claim = next(claim for claim in claims if claim is not None)
    with pytest.raises(RuntimeError):
        process_batch(
            apply_setup["worker"],
            claim,
            checkpoint=lambda point: (_ for _ in ()).throw(RuntimeError(point)),
        )
    assert rows(apply_setup) == []
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.snapshot_apply SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": apply_setup["tenants"][0]},
        )
    drain(apply_setup)
    assert len(rows(apply_setup)) == 1


@pytest.mark.parametrize("column", ["authority_generation", "scope_epoch"])
def test_changed_authority_fence_supersedes_without_mutation(apply_setup, column):
    ready(apply_setup, [item("blocked")])
    request(apply_setup)
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text(
                f"UPDATE platform.ownership_scope SET {column}={column}+1 WHERE tenant_id=:tenant"
            ),
            {"tenant": apply_setup["tenants"][0]},
        )
    claim = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "worker", 30)
    assert claim is not None and process_batch(apply_setup["worker"], claim) == "superseded"
    assert rows(apply_setup) == []


def test_scope_and_tenant_isolation_and_newer_snapshot_supersedes_old(apply_setup):
    ready(apply_setup, [item("old")], "old")
    ready(apply_setup, [item("new")], "new")
    assert request(apply_setup, "old").status_code == 202
    assert request(apply_setup, "new").status_code == 202
    old = apply_setup["client"].get("/v1/snapshots/old/apply", headers=auth(apply_setup)).json()
    assert old["status"] == "superseded"
    isolated = post(
        apply_setup,
        body(event_id="tenant-b-overlap"),
        token=apply_setup["tokens"][1],
    )
    assert isolated.status_code == 202
    assert (
        apply_setup["client"]
        .get("/v1/snapshots/new/apply", headers=auth(apply_setup, 1))
        .status_code
        == 404
    )
    drain(apply_setup)
    assert [row["item_id"] for row in rows(apply_setup)] == ["new"]


def test_concurrent_single_item_mutation_is_serialized_before_snapshot_diff(apply_setup):
    original = post(
        apply_setup,
        body(
            entity={"type": "item", "id": "race"}, event_id="race-create", payload={"title": "v1"}
        ),
    ).json()
    ready(apply_setup, [item("race", "snapshot")])
    replacement = body(
        entity={"type": "item", "id": "race"},
        event_id="race-replace",
        operation="replace",
        incarnation=original["entity"]["incarnation"],
        payload={"title": "manual"},
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": 1,
            "expected_domain_revision": 1,
        },
    )
    assert post(apply_setup, replacement).status_code == 202
    apply = request(apply_setup)
    assert apply.status_code == 202
    assert apply.json()["status"] == "superseded"
    assert apply.json()["failure_reason"] == "mutation_revision_changed"
    assert apply.json()["expected_mutation_revision"] == 1
    assert apply.json()["current_mutation_revision"] == 2
    drain(apply_setup)
    state = rows(apply_setup)[0]
    assert state["metadata"] == {"title": "manual"} and state["head_revision"] == 2


def test_stale_snapshot_cannot_overwrite_newer_lifecycle(apply_setup):
    created = post(apply_setup).json()
    ready(apply_setup, [item("same-item", "snapshot")])
    visibility = body(
        event_id="newer-lifecycle",
        domain="lifecycle",
        operation="set_visibility",
        incarnation=created["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": 1,
            "expected_domain_revision": 1,
        },
        payload={"active": True},
    )
    assert post(apply_setup, visibility).status_code == 202
    result = request(apply_setup).json()
    assert result["status"] == "superseded"
    state = rows(apply_setup)[0]
    assert state["lifecycle"] == "active" and state["metadata"] == {"title": "A canonical item"}


def test_stale_complete_snapshot_cannot_delete_newer_created_item(apply_setup):
    ready(apply_setup, [item("kept")])
    assert (
        post(
            apply_setup,
            body(entity={"type": "item", "id": "newer"}, event_id="newer-create"),
        ).status_code
        == 202
    )
    assert request(apply_setup).json()["status"] == "superseded"
    assert {row["item_id"]: row["lifecycle"] for row in rows(apply_setup)} == {
        "newer": "unpublished"
    }


def test_stale_complete_snapshot_cannot_delete_newer_updated_item(apply_setup):
    created = post(apply_setup).json()
    ready(apply_setup, [item("other")])
    replacement = body(
        event_id="newer-update",
        operation="replace",
        incarnation=created["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": 1,
            "expected_domain_revision": 1,
        },
        payload={"title": "newer"},
    )
    assert post(apply_setup, replacement).status_code == 202
    assert request(apply_setup).json()["status"] == "superseded"
    state = rows(apply_setup)[0]
    assert state["lifecycle"] == "unpublished" and state["metadata"] == {"title": "newer"}


def test_incomplete_snapshot_cannot_apply_or_delete_absent_item(apply_setup):
    assert post(apply_setup).status_code == 202
    observed = checkpoint(apply_setup).json()
    create(
        apply_setup,
        {
            "schema_version": "1.0",
            "snapshot_id": "partial",
            "scope_id": "items",
            "authority_generation": observed["authority_generation"],
            "scope_epoch": observed["scope_epoch"],
            "expected_mutation_revision": observed["mutation_revision"],
        },
    )
    assert put(apply_setup, 0, [item("other")], snapshot="partial").status_code == 202
    blocked = request(apply_setup, "partial")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "SNAPSHOT_NOT_READY"
    state = rows(apply_setup)[0]
    assert state["item_id"] == "same-item" and state["lifecycle"] == "unpublished"


def test_fresh_apply_advances_mutation_revision_and_scope_epoch(apply_setup):
    ready(apply_setup, [item("fresh")])
    accepted = request(apply_setup).json()
    assert accepted["status"] == "pending"
    assert accepted["expected_mutation_revision"] == 0
    drain(apply_setup)
    applied = request(apply_setup).json()
    recovered = checkpoint(apply_setup).json()
    assert applied["status"] == "applied"
    assert applied["current_mutation_revision"] == 1
    assert recovered["mutation_revision"] == 1
    assert recovered["scope_epoch"] == 2
    assert rows(apply_setup)[0]["scope_epoch"] == 2


def test_incremental_mutation_cannot_interleave_between_apply_batches(apply_setup):
    ready(apply_setup, [item("a", "snapshot-a"), item("b", "snapshot-b")])
    assert request(apply_setup).status_code == 202
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.snapshot_apply SET batch_size=1 WHERE tenant_id=:tenant"),
            {"tenant": apply_setup["tenants"][0]},
        )
    first = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "first", 30)
    assert first is not None and process_batch(apply_setup["worker"], first) == "pending"

    conflicting = post(
        apply_setup,
        body(entity={"type": "item", "id": "between"}, event_id="between-batches"),
    )
    assert conflicting.status_code == 409
    assert conflicting.json()["error"]["code"] == "SNAPSHOT_FENCE_CONFLICT"
    assert [row["item_id"] for row in rows(apply_setup)] == ["a"]

    drain(apply_setup)
    assert request(apply_setup).json()["status"] == "applied"
    assert [row["item_id"] for row in rows(apply_setup)] == ["a", "b"]
    stale_retry = post(
        apply_setup,
        body(entity={"type": "item", "id": "between"}, event_id="between-batches"),
    )
    assert stale_retry.status_code == 409
    assert stale_retry.json()["error"]["code"] == "SCOPE_FENCE_CONFLICT"


def test_worker_reclaim_keeps_incremental_scope_fence(apply_setup):
    ready(apply_setup, [item("recover")])
    request(apply_setup)
    dead = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "dead", 1)
    assert dead is not None
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.snapshot_apply
            SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"""),
            {"tenant": apply_setup["tenants"][0]},
        )
    blocked = post(
        apply_setup,
        body(entity={"type": "item", "id": "during-reclaim"}, event_id="during-reclaim"),
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "SNAPSHOT_FENCE_CONFLICT"
    recovered = claim_apply(apply_setup["worker"], apply_setup["tenants"][0], "live", 30)
    assert recovered is not None
    process_batch(apply_setup["worker"], recovered)
    drain(apply_setup)
    assert request(apply_setup).json()["status"] == "applied"


def test_snapshots_at_different_mutation_revisions_are_deterministic(apply_setup):
    ready(apply_setup, [item("state", "old-observation")], "old")
    created = post(
        apply_setup,
        body(entity={"type": "item", "id": "state"}, event_id="incremental-state"),
    )
    assert created.status_code == 202
    ready(apply_setup, [item("state", "current-observation")], "current")

    old = request(apply_setup, "old").json()
    assert old["status"] == "superseded"
    assert old["failure_reason"] == "mutation_revision_changed"
    current = request(apply_setup, "current").json()
    assert current["status"] == "pending"
    drain(apply_setup)
    state = rows(apply_setup)[0]
    assert state["metadata"] == {"title": "current-observation"}


def test_diagnostics_are_bounded_scoped_and_read_only(apply_setup):
    statuses = ("pending", "retry_wait", "applying", "applied", "failed", "superseded")
    for status in statuses:
        snapshot = f"diagnostic-{status}"
        ready(apply_setup, [item(snapshot)], snapshot)
        assert request(apply_setup, snapshot).status_code == 202
    for number in range(10):
        snapshot = f"diagnostic-terminal-{number}"
        ready(apply_setup, [item(snapshot)], snapshot)
        assert request(apply_setup, snapshot).status_code == 202
    # Requests above intentionally exercise the normal newer-snapshot supersession rule.
    # Build the diagnostic state matrix only after it has finished.
    for status in statuses:
        snapshot = f"diagnostic-{status}"
        assignments = [f"status='{status}'"]
        if status in ("pending", "retry_wait", "applying"):
            assignments.extend(["completed_at=NULL", "failure_reason=NULL"])
        if status == "retry_wait":
            assignments.append("next_attempt_at=clock_timestamp()+interval '1 hour'")
        if status == "applying":
            assignments.extend(
                [
                    "worker_id='diagnostic-worker'",
                    f"lease_token='{uuid4()}'",
                    "lease_until=clock_timestamp()+interval '1 hour'",
                ]
            )
        if status == "applied":
            assignments.extend(
                ["phase='done'", "completed_at=clock_timestamp()", "failure_reason=NULL"]
            )
        if status in ("failed", "superseded"):
            assignments.extend(
                ["completed_at=clock_timestamp()", f"failure_reason='test_{status}'"]
            )
        with apply_setup["admin"].begin() as connection:
            connection.execute(
                text(
                    f"UPDATE platform.snapshot_apply SET {','.join(assignments)} "
                    "WHERE tenant_id=:tenant AND snapshot_id=:snapshot"
                ),
                {"tenant": apply_setup["tenants"][0], "snapshot": snapshot},
            )
    for number in range(10):
        snapshot = f"diagnostic-terminal-{number}"
        status = "superseded" if number == 9 else "failed"
        with apply_setup["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.snapshot_apply SET status=:status,
                  completed_at=clock_timestamp(),failure_reason=:reason
                  WHERE tenant_id=:tenant AND snapshot_id=:snapshot"""),
                {
                    "tenant": apply_setup["tenants"][0],
                    "snapshot": snapshot,
                    "status": status,
                    "reason": f"test_{status}",
                },
            )
    with apply_setup["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.snapshot_apply SET requested_at=clock_timestamp()-interval '2 hours'
              WHERE tenant_id=:tenant AND snapshot_id='diagnostic-pending'"""),
            {"tenant": apply_setup["tenants"][0]},
        )
    before = []
    with apply_setup["admin"].connect() as connection:
        before = connection.execute(
            text("""SELECT snapshot_id,status,worker_id,lease_until FROM platform.snapshot_apply
              WHERE tenant_id=:tenant ORDER BY snapshot_id"""),
            {"tenant": apply_setup["tenants"][0]},
        ).all()
    response = apply_setup["client"].get(
        "/v1/snapshot-apply/diagnostics", headers=auth(apply_setup)
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["counts"] == {
        "pending": 1,
        "retry_wait": 1,
        "applying": 1,
        "applied": 1,
        "superseded": 2,
        "failed": 10,
    }
    assert payload["oldest_actionable_requested_at"] is not None
    assert payload["oldest_actionable_age_seconds"] >= 7_200
    assert {entry["status"] for entry in payload["recent_terminal"]} == {"failed", "superseded"}
    assert len(payload["recent_terminal"]) == 10
    with apply_setup["admin"].connect() as connection:
        after = connection.execute(
            text("""SELECT snapshot_id,status,worker_id,lease_until FROM platform.snapshot_apply
              WHERE tenant_id=:tenant ORDER BY snapshot_id"""),
            {"tenant": apply_setup["tenants"][0]},
        ).all()
    assert after == before
    assert apply_setup["client"].get(
        "/v1/snapshot-apply/diagnostics", headers=auth(apply_setup, 1)
    ).json()["counts"] == {
        "pending": 0,
        "retry_wait": 0,
        "applying": 0,
        "applied": 0,
        "superseded": 0,
        "failed": 0,
    }
    assert apply_setup["client"].get("/v1/snapshot-apply/diagnostics").status_code == 401
