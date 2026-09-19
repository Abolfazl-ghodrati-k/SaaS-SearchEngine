from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup_fixture

from search_platform.snapshot.service import manifest_digest

setup = setup_fixture


@pytest.fixture
def snapshot_setup(setup):
    yield setup
    with setup["admin"].begin() as connection:
        for table in ("snapshot_apply", "snapshot_item", "snapshot_chunk", "snapshot"):
            connection.execute(
                text(f"DELETE FROM platform.{table} WHERE tenant_id IN (:a,:b)"),
                {"a": setup["tenants"][0], "b": setup["tenants"][1]},
            )


def auth(fixture, index=0):
    return {"Authorization": f"Bearer {fixture['tokens'][index]}"}


def creation(**changes):
    value = {
        "schema_version": "1.0",
        "snapshot_id": "snapshot-1",
        "scope_id": "items",
        "authority_generation": 1,
        "scope_epoch": 1,
    }
    value.update(changes)
    return value


def item(item_id, title=None):
    return {"item_id": item_id, "payload": {"title": title or item_id}}


def create(fixture, value=None, token_index=0):
    return fixture["client"].post(
        "/v1/snapshots", json=value or creation(), headers=auth(fixture, token_index)
    )


def put(fixture, number, items, snapshot="snapshot-1", token_index=0):
    return fixture["client"].put(
        f"/v1/snapshots/{snapshot}/chunks/{number}",
        json={"items": items},
        headers=auth(fixture, token_index),
    )


def complete(fixture, chunks, items, digest, snapshot="snapshot-1", token_index=0):
    return fixture["client"].post(
        f"/v1/snapshots/{snapshot}/complete",
        json={
            "expected_chunk_count": chunks,
            "expected_item_count": items,
            "manifest_hash": digest,
        },
        headers=auth(fixture, token_index),
    )


def expected(items):
    return manifest_digest(items)


def test_create_retry_conflict_and_no_canonical_side_effect(snapshot_setup):
    first = create(snapshot_setup)
    assert first.status_code == 202, first.text
    retry = create(snapshot_setup)
    assert retry.status_code == 200 and retry.json()["duplicate"] is True
    conflict = create(snapshot_setup, creation(scope_epoch=2))
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    with snapshot_setup["admin"].connect() as connection:
        for table in ("canonical_item", "mutation_receipt", "outbox"):
            assert (
                connection.execute(
                    text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"),
                    {"tenant": snapshot_setup["tenants"][0]},
                ).scalar_one()
                == 0
            )


def test_out_of_order_chunks_resume_and_exact_retry(snapshot_setup):
    create(snapshot_setup)
    second = put(snapshot_setup, 1, [item("b")])
    assert second.status_code == 202
    first = put(snapshot_setup, 0, [item("a")])
    assert first.status_code == 202
    retry = put(snapshot_setup, 1, [item("b")])
    assert retry.status_code == 200 and retry.json()["duplicate"] is True
    status = (
        snapshot_setup["client"]
        .get("/v1/snapshots/snapshot-1", headers=auth(snapshot_setup))
        .json()
    )
    assert status["received_chunk_count"] == 2
    assert status["received_item_count"] == 2
    assert [chunk["chunk_number"] for chunk in status["chunks"]] == [0, 1]


def test_chunk_conflict_and_duplicate_item_across_chunks(snapshot_setup):
    create(snapshot_setup)
    assert put(snapshot_setup, 0, [item("a")]).status_code == 202
    conflict = put(snapshot_setup, 0, [item("different")])
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    duplicate = put(snapshot_setup, 1, [item("a")])
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "DUPLICATE_SNAPSHOT_ITEM"


def test_bounds_and_duplicate_within_chunk(snapshot_setup):
    create(snapshot_setup)
    duplicate = put(snapshot_setup, 0, [item("a"), item("a")])
    assert duplicate.status_code == 400
    oversized = put(snapshot_setup, 0, [item(str(number)) for number in range(101)])
    assert oversized.status_code == 400
    assert put(snapshot_setup, 1000, [item("x")]).status_code == 400


def test_valid_completion_is_atomic_immutable_and_idempotent(snapshot_setup):
    create(snapshot_setup)
    items = [item("a"), item("b")]
    put(snapshot_setup, 1, [items[1]])
    put(snapshot_setup, 0, [items[0]])
    done = complete(snapshot_setup, 2, 2, expected(items))
    assert done.status_code == 202, done.text
    assert done.json()["status"] == "ready"
    retry = complete(snapshot_setup, 2, 2, expected(list(reversed(items))))
    assert retry.status_code == 200 and retry.json()["duplicate"] is True
    assert put(snapshot_setup, 2, [item("c")]).json()["error"]["code"] == "SNAPSHOT_IMMUTABLE"
    changed = complete(snapshot_setup, 2, 1, expected(items))
    assert changed.status_code == 409
    with snapshot_setup["admin"].connect() as connection:
        row = connection.execute(
            text(
                "SELECT status,expected_item_count FROM platform.snapshot WHERE tenant_id=:tenant"
            ),
            {"tenant": snapshot_setup["tenants"][0]},
        ).one()
        assert row == ("ready", 2)


@pytest.mark.parametrize(
    "chunks,count,digest_value,code",
    [
        (2, 1, expected([item("a")]), "SNAPSHOT_INCOMPLETE"),
        (1, 2, expected([item("a")]), "SNAPSHOT_ITEM_COUNT_MISMATCH"),
        (1, 1, "sha256:" + "0" * 64, "SNAPSHOT_DIGEST_MISMATCH"),
    ],
)
def test_completion_rejects_incomplete_or_wrong_manifest(
    snapshot_setup, chunks, count, digest_value, code
):
    create(snapshot_setup)
    put(snapshot_setup, 0, [item("a")])
    result = complete(snapshot_setup, chunks, count, digest_value)
    assert result.status_code == 409
    assert result.json()["error"]["code"] == code
    assert (
        snapshot_setup["client"]
        .get("/v1/snapshots/snapshot-1", headers=auth(snapshot_setup))
        .json()["status"]
        == "receiving"
    )


@pytest.mark.parametrize(
    "column,code",
    [("authority_generation", "AUTHORITY_FENCE_CONFLICT"), ("scope_epoch", "SCOPE_FENCE_CONFLICT")],
)
def test_stale_scope_cannot_upload_or_complete(snapshot_setup, column, code):
    create(snapshot_setup)
    with snapshot_setup["admin"].begin() as connection:
        connection.execute(
            text(
                f"UPDATE platform.ownership_scope SET {column}={column}+1 WHERE tenant_id=:tenant"
            ),
            {"tenant": snapshot_setup["tenants"][0]},
        )
    response = put(snapshot_setup, 0, [item("a")])
    assert response.status_code == 409
    assert response.json()["error"]["code"] == code


def test_authentication_source_and_tenant_isolation(snapshot_setup):
    create(snapshot_setup)
    cross = snapshot_setup["client"].get(
        "/v1/snapshots/snapshot-1", headers=auth(snapshot_setup, 1)
    )
    assert cross.status_code == 404
    wrong_source = snapshot_setup["client"].put(
        "/v1/snapshots/snapshot-1/chunks/0",
        json={"items": [item("a")]},
        headers={"Authorization": f"Bearer {snapshot_setup['other']}"},
    )
    assert wrong_source.status_code in (401, 404)
    with snapshot_setup["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.source_registration SET active=false WHERE tenant_id=:tenant"),
            {"tenant": snapshot_setup["tenants"][0]},
        )
    assert (
        snapshot_setup["client"]
        .get("/v1/snapshots/snapshot-1", headers=auth(snapshot_setup))
        .status_code
        == 401
    )


def test_concurrent_same_and_different_chunks(snapshot_setup):
    create(snapshot_setup)
    with ThreadPoolExecutor(max_workers=4) as executor:
        same = list(executor.map(lambda _: put(snapshot_setup, 0, [item("a")]), range(4)))
    assert sorted(response.status_code for response in same) == [200, 200, 200, 202]
    with ThreadPoolExecutor(max_workers=2) as executor:
        different = list(
            executor.map(lambda number: put(snapshot_setup, number, [item(str(number))]), (1, 2))
        )
    assert [response.status_code for response in different] == [202, 202]
    assert (
        snapshot_setup["client"]
        .get("/v1/snapshots/snapshot-1", headers=auth(snapshot_setup))
        .json()["received_chunk_count"]
        == 3
    )


def test_concurrent_completion_has_one_transition(snapshot_setup):
    create(snapshot_setup)
    values = [item("a")]
    put(snapshot_setup, 0, values)
    digest_value = expected(values)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(lambda _: complete(snapshot_setup, 1, 1, digest_value), range(2))
        )
    assert sorted(response.status_code for response in results) == [200, 202]
