"""Object integrity, bounded checkpoints, resume and source isolation."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from test_acceptance import body, counts
from test_acceptance import setup as setup
from test_snapshot import auth

from search_platform.ingestion import bulk, objects
from search_platform.projection.store import LeaseLost
from search_platform.tenancy.authentication import verify_bearer


def prepare(f, records, id="bulk"):
    client = f["client"]
    response = client.post(
        "/v1/canonical/bulk-operations",
        json={"operation_id": id, "expected_chunks": 1, "expected_records": len(records)},
        headers=auth(f),
    )
    assert response.status_code == 201, response.text
    response = client.put(
        f"/v1/canonical/bulk-operations/{id}/records/0", json={"records": records}, headers=auth(f)
    )
    assert response.status_code == 200, response.text
    for action in ("validate", "commit"):
        response = client.post(
            f"/v1/canonical/bulk-operations/{id}/actions/{action}", headers=auth(f)
        )
        assert response.status_code == 200, response.text
    return verify_bearer("Bearer " + f["tokens"][0], f["settings"]), objects.ObjectStore(
        f["settings"].object_storage_directory
    )


def status(f, id="bulk", index=0):
    return f["client"].get(f"/v1/canonical/bulk-operations/{id}", headers=auth(f, index))


def test_records_follow_canonical_validation_duplicate_and_rejection_paths(setup):
    f = setup
    claims, store = prepare(
        f, [body(), body(), body(event_id="invalid", payload={"unexpected": True})]
    )
    assert counts(f) == [0, 0, 0, 0]
    work = bulk.claim(f["runtime"], claims)
    assert bulk.process(f["runtime"], claims, store, work) == "completed"
    assert status(f).json()["accepted"] == 2
    assert status(f).json()["rejected"] == 1
    assert counts(f) == [1, 1, 1, 1]
    assert status(f, index=1).status_code == 404


def test_bulk_checkpoint_crash_rolls_back_canonical_and_outcomes(setup):
    f = setup
    claims, store = prepare(
        f, [body(), body(event_id="second", entity={"type": "item", "id": "second"})]
    )
    work = bulk.claim(f["runtime"], claims)

    def crash(point):
        if point == "before_bulk_checkpoint":
            raise RuntimeError("crash")

    with pytest.raises(RuntimeError):
        bulk.process(f["runtime"], claims, store, work, checkpoint=crash)
    assert counts(f) == [0, 0, 0, 0]
    assert bulk.process(f["runtime"], claims, store, work) == "completed"
    assert counts(f) == [2, 2, 2, 2]


def test_bulk_record_racing_normal_cas_has_one_winner_and_durable_conflict(setup):
    from test_acceptance import post
    from test_mutation_lifecycle import mutation

    f = setup
    initial = post(f).json()
    imported = mutation("replace", initial, event="bulk-race", payload={"title": "bulk winner"})
    ordinary = mutation(
        "replace", initial, event="ordinary-race", payload={"title": "ordinary winner"}
    )
    claims, store = prepare(f, [imported])
    work = bulk.claim(f["runtime"], claims)
    with ThreadPoolExecutor(2) as pool:
        background = pool.submit(bulk.process, f["runtime"], claims, store, work)
        normal = pool.submit(post, f, ordinary)
        assert background.result() == "completed"
        response = normal.result()
    assert response.status_code in (202, 409), response.text
    with f["admin"].connect() as c:
        row = c.execute(
            text(
                "SELECT head_revision,domain_revision,metadata FROM platform.canonical_item WHERE tenant_id=:t"
            ),
            {"t": f["tenants"][0]},
        ).one()
        outcome = c.execute(
            text("SELECT outcome FROM platform.bulk_outcome WHERE tenant_id=:t"),
            {"t": f["tenants"][0]},
        ).scalar_one()
    assert row.head_revision == row.domain_revision == 2
    if response.status_code == 202:
        assert row.metadata["title"] == "ordinary winner" and outcome["status"] == "conflicted"
    else:
        assert row.metadata["title"] == "bulk winner" and outcome["status"] == "accepted"
    assert counts(f) == [2, 2, 2, 1]


def test_stale_worker_takeover_cannot_commit_and_duplicate_claims_are_exclusive(setup):
    f = setup
    claims, store = prepare(f, [body()])
    with ThreadPoolExecutor(2) as pool:
        claims_found = list(pool.map(lambda _: bulk.claim(f["runtime"], claims), range(2)))
    old = next(work for work in claims_found if work is not None)
    assert sum(work is not None for work in claims_found) == 1
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.bulk_operation SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": f["tenants"][0]},
        )
    new = bulk.claim(f["runtime"], claims)
    with pytest.raises(LeaseLost):
        bulk.process(f["runtime"], claims, store, old)
    assert bulk.process(f["runtime"], claims, store, new) == "completed"


def test_manifest_missing_corrupt_and_cross_tenant_object_rejection(setup, tmp_path):
    f = setup
    store = objects.ObjectStore(tmp_path)
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    checksum = store.put(f["tenants"][0], "source", b"{}\n")
    store.path(f["tenants"][0], "source", checksum).write_bytes(b"bad")
    from search_platform.contracts.errors import AcceptanceError

    with pytest.raises(AcceptanceError) as exc:
        store.get(f["tenants"][0], "source", checksum, 3)
    assert exc.value.error.code == "OBJECT_INTEGRITY_FAILURE"
    with pytest.raises(AcceptanceError) as exc:
        store.get(f["tenants"][1], "source", checksum, 3)
    assert exc.value.error.code == "OBJECT_UNAVAILABLE"
    from search_platform.contracts.bulk import BulkCreate, ObjectChunk

    obj = objects.upload(f["runtime"], claims, store, b"{}\n")
    other = verify_bearer("Bearer " + f["tokens"][1], f["settings"])
    bulk.create(
        f["runtime"], other, BulkCreate(operation_id="bulk", expected_chunks=1, expected_records=1)
    )
    with pytest.raises(AcceptanceError) as exc:
        bulk.register(
            f["runtime"],
            other,
            "bulk",
            0,
            ObjectChunk(object_id=obj["object_id"], checksum=checksum, record_count=1),
        )
    assert exc.value.status == 404
    with pytest.raises(AcceptanceError):
        bulk.transition(f["runtime"], other, "bulk", "validate", store)


@pytest.mark.parametrize("point", ["before_bulk_checkpoint", "after_bulk_checkpoint"])
def test_real_process_kill_import_checkpoint_resumes_without_double_acceptance(setup, point):
    from rich_crash_support import kill_at

    f = setup
    claims, store = prepare(f, [body()])
    kill_at(f, "bulk", point)
    if point == "before_bulk_checkpoint":
        assert counts(f) == [0, 0, 0, 0]
        with f["admin"].begin() as c:
            c.execute(
                text(
                    "UPDATE platform.bulk_operation SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
                ),
                {"tenant": f["tenants"][0]},
            )
        work = bulk.claim(f["runtime"], claims)
        assert work is not None
        assert bulk.process(f["runtime"], claims, store, work) == "completed"
    else:
        assert bulk.claim(f["runtime"], claims) is None
    assert counts(f) == [1, 1, 1, 1]
    assert status(f).json()["accepted"] == 1


def test_public_status_hides_lease_and_outcomes_are_bounded_source_private(setup):
    f = setup
    claims, store = prepare(f, [body(), body(), body(event_id="bad", payload={"bad": True})])
    work = bulk.claim(f["runtime"], claims)
    assert (
        not {"token", "principal_id", "credential_version", "create_hash"} & status(f).json().keys()
    )
    bulk.process(f["runtime"], claims, store, work)
    path = "/v1/canonical/bulk-operations/bulk/outcomes"
    first = f["client"].get(path + "?limit=2", headers=auth(f))
    assert first.status_code == 200, first.text
    assert [r["outcome"]["status"] for r in first.json()["outcomes"]] == ["accepted", "duplicate"]
    second = f["client"].get(path + "?after=1&limit=2", headers=auth(f))
    assert second.json()["outcomes"][0]["outcome"]["status"] == "rejected"
    assert second.json()["next_after"] is None
    assert f["client"].get(path, headers=auth(f, 1)).status_code == 404


def test_status_does_not_wait_for_a_processing_checkpoint_lock(setup):
    from search_platform.tenancy.authentication import authenticated_transaction

    f = setup
    claims, store = prepare(f, [body()])
    work = bulk.claim(f["runtime"], claims)
    with authenticated_transaction(f["runtime"], claims) as (locked, _):
        locked.execute(
            text("SELECT 1 FROM platform.bulk_operation WHERE operation_id='bulk' FOR UPDATE")
        )
        # Fail deterministically if status ever tries to lock the leased row.
        with authenticated_transaction(f["runtime"], claims) as (reader, _):
            reader.execute(text("SET LOCAL lock_timeout='100ms'"))
            # transition accepts a connection at runtime like the existing
            # authenticated_transaction convention; no canonical write occurs.
            row = bulk.transition(reader, claims, "bulk", "status", store)
            assert row["state"] == "processing" and row["accepted"] == 0
    assert bulk.process(f["runtime"], claims, store, work) == "completed"
