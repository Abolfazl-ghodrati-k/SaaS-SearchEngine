from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup_fixture

from search_platform.snapshot.service import manifest_digest

setup = setup_fixture


@pytest.fixture
def snapshot_setup(setup):
    try:
        yield setup
    finally:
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
        "expected_mutation_revision": 0,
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


def checkpoint(fixture, token_index=0):
    return fixture["client"].get(
        "/v1/canonical/scopes/items/checkpoint", headers=auth(fixture, token_index)
    )


def test_snapshot_fixture_reclaims_owned_snapshot_when_body_raises(setup):
    with pytest.raises(RuntimeError, match="fixture body failed"):
        with contextmanager(snapshot_setup.__wrapped__)(setup) as fixture:
            response = create(fixture)
            assert response.status_code == 202, response.text
            raise RuntimeError("fixture body failed")
    with setup["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.snapshot WHERE tenant_id=:tenant"),
                {"tenant": setup["tenants"][0]},
            ).scalar_one()
            == 0
        )


def test_empty_manifest_uses_the_canonical_digest_algorithm():
    assert expected([]) == "sha256:4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"


def test_zero_item_snapshot_completes_without_chunks_and_retries_exactly(snapshot_setup):
    created = create(snapshot_setup)
    assert created.status_code == 202, created.text
    assert created.json()["received_chunk_count"] == 0
    assert created.json()["received_item_count"] == 0
    assert create(snapshot_setup).status_code == 200

    completed = complete(snapshot_setup, 0, 0, expected([]))
    assert completed.status_code == 202, completed.text
    assert completed.json()["status"] == "ready"
    assert completed.json()["expected_chunk_count"] == 0
    assert completed.json()["expected_item_count"] == 0
    assert completed.json()["chunks"] == []

    retry = complete(snapshot_setup, 0, 0, expected([]))
    assert retry.status_code == 200
    assert retry.json()["duplicate"] is True


@pytest.mark.parametrize(
    "chunks,count,digest_value,code",
    [
        (1, 0, expected([]), "SNAPSHOT_INCOMPLETE"),
        (0, 1, expected([]), "SNAPSHOT_ITEM_COUNT_MISMATCH"),
        (0, 0, "sha256:" + "0" * 64, "SNAPSHOT_DIGEST_MISMATCH"),
    ],
)
def test_zero_chunk_completion_rejects_inconsistent_counts_and_manifest(
    snapshot_setup, chunks, count, digest_value, code
):
    assert create(snapshot_setup).status_code == 202
    response = complete(snapshot_setup, chunks, count, digest_value)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == code


def test_declared_zero_chunks_rejects_uploaded_chunk_and_empty_chunk_is_invalid(snapshot_setup):
    assert create(snapshot_setup).status_code == 202
    empty_chunk = put(snapshot_setup, 0, [])
    assert empty_chunk.status_code == 400
    assert empty_chunk.json()["error"]["code"] == "SCHEMA_VALIDATION_FAILED"
    assert put(snapshot_setup, 0, [item("unexpected")]).status_code == 202
    response = complete(snapshot_setup, 0, 0, expected([]))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SNAPSHOT_INCOMPLETE"


@pytest.mark.parametrize(
    "column,code",
    [("authority_generation", "AUTHORITY_FENCE_CONFLICT"), ("scope_epoch", "SCOPE_FENCE_CONFLICT")],
)
def test_zero_item_completion_obeys_scope_fences(snapshot_setup, column, code):
    assert create(snapshot_setup).status_code == 202
    with snapshot_setup["admin"].begin() as connection:
        connection.execute(
            text(
                f"UPDATE platform.ownership_scope SET {column}={column}+1 WHERE tenant_id=:tenant"
            ),
            {"tenant": snapshot_setup["tenants"][0]},
        )
    response = complete(snapshot_setup, 0, 0, expected([]))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == code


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


def test_creation_requires_and_persists_observation_mutation_revision(snapshot_setup):
    missing = creation()
    missing.pop("expected_mutation_revision")
    response = create(snapshot_setup, missing)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "SCHEMA_VALIDATION_FAILED"

    created = create(snapshot_setup)
    assert created.status_code == 202
    assert created.json()["expected_mutation_revision"] == 0
    with snapshot_setup["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT expected_mutation_revision FROM platform.snapshot
            WHERE tenant_id=:tenant AND snapshot_id='snapshot-1'"""),
                {"tenant": snapshot_setup["tenants"][0]},
            ).scalar_one()
            == 0
        )


def test_creation_rejects_stale_observation_with_bounded_guidance(snapshot_setup):
    from test_acceptance import post

    assert post(snapshot_setup).status_code == 202
    response = create(snapshot_setup, creation(expected_mutation_revision=0))
    assert response.status_code == 409
    assert response.json()["error"] == {
        "code": "SNAPSHOT_FENCE_CONFLICT",
        "message": "Scope mutation revision changed; refresh and rebuild the snapshot.",
        "retryable": False,
        "retry_after_ms": None,
        "field_errors": [],
        "details": {"expected_mutation_revision": 0, "current_mutation_revision": 1},
        "operation_id": None,
        "receipt_id": None,
    }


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


def test_completed_snapshot_keeps_immutable_observation_revision(snapshot_setup):
    create(snapshot_setup)
    values = [item("a")]
    put(snapshot_setup, 0, values)
    completed = complete(snapshot_setup, 1, 1, expected(values))
    assert completed.json()["expected_mutation_revision"] == 0
    retry = complete(snapshot_setup, 1, 1, expected(values))
    assert retry.json()["expected_mutation_revision"] == 0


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


def test_openapi_requires_public_snapshot_observation_fence(snapshot_setup):
    schema = snapshot_setup["client"].get("/openapi.json").json()
    creation_schema = schema["components"]["schemas"]["SnapshotCreate"]
    assert "expected_mutation_revision" in creation_schema["required"]
    assert creation_schema["properties"]["expected_mutation_revision"]["minimum"] == 0
    completion_schema = schema["components"]["schemas"]["SnapshotComplete"]
    assert completion_schema["properties"]["expected_chunk_count"]["minimum"] == 0
    assert completion_schema["properties"]["expected_item_count"]["minimum"] == 0
    chunk_schema = schema["components"]["schemas"]["SnapshotChunk"]
    assert chunk_schema["properties"]["items"]["minItems"] == 1
    assert schema["paths"]["/v1/snapshots/{snapshot_id}/apply"]["post"]["responses"]["409"][
        "content"
    ]["application/json"]["schema"] == {"$ref": "#/components/schemas/ErrorResponse"}
