import hashlib
from uuid import UUID

import pytest
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_indexing import indexing as indexing_fixture
from test_projection import projection as projection_fixture
from test_search import get, searchable_generation

from search_platform.indexing.document import canonical_json, convert, index_name
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim as claim_visibility
from search_platform.indexing.visibility import process as process_visibility
from search_platform.projection.store import claim_work, complete_work, read_snapshot
from search_platform.projection.worker import process_claim

setup = setup_fixture
projection = projection_fixture
indexing = indexing_fixture


def mutation(operation, accepted, *, event, title=None, **changes):
    value = body(
        event_id=event,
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
    if operation == "patch":
        value["field_mask"] = ["title"]
    value.update(changes)
    return value


def canonical(fixture):
    with fixture["admin"].connect() as connection:
        return (
            connection.execute(
                text("SELECT * FROM platform.canonical_item WHERE tenant_id=:tenant"),
                {"tenant": fixture["tenants"][0]},
            )
            .mappings()
            .one()
        )


def test_replace_and_patch_use_exact_revision_fences_and_are_idempotent(setup):
    created = post(setup).json()
    replace_body = mutation("replace", created, event="replace", title="Replacement")
    replaced_response = post(setup, replace_body)
    assert replaced_response.status_code == 202, replaced_response.text
    replaced = replaced_response.json()
    assert replaced["result"]["head_revision"] == 2
    assert replaced["result"]["domain_revision"] == 2
    assert replaced["entity"]["incarnation"] == created["entity"]["incarnation"]
    duplicate = post(setup, replace_body)
    assert duplicate.status_code == 200
    assert duplicate.json() == {**replaced, "duplicate": True}

    stale = post(setup, mutation("patch", created, event="stale", title="Stale"))
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "REVISION_CONFLICT"
    patched_response = post(
        setup, mutation("patch", replaced, event="patch", title="Patched title")
    )
    assert patched_response.status_code == 202, patched_response.text
    assert canonical(setup)["metadata"] == {"title": "Patched title"}


@pytest.mark.parametrize(
    "field_mask,payload",
    [([], {"title": "x"}), (["title", "title"], {"title": "x"}), (["title"], {})],
)
def test_patch_mask_is_explicit_and_exact(setup, field_mask, payload):
    created = post(setup).json()
    value = mutation("patch", created, event="bad-patch", title="x")
    value["field_mask"] = field_mask
    value["payload"] = payload
    response = post(setup, value)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "SCHEMA_VALIDATION_FAILED"


def test_delete_retains_tombstone_and_only_recreate_changes_incarnation(setup):
    created = post(setup).json()
    deleted_response = post(setup, mutation("delete", created, event="delete"))
    assert deleted_response.status_code == 202, deleted_response.text
    deleted = deleted_response.json()
    state = canonical(setup)
    assert state["lifecycle"] == "tombstoned"
    assert state["metadata"] == {}
    assert state["deleted_at"] is not None
    assert state["deletion_head_revision"] == state["head_revision"] == 2
    assert state["domain_revision"] == 1

    ordinary = post(setup, mutation("replace", deleted, event="replace-deleted", title="No"))
    assert ordinary.status_code == 409
    assert ordinary.json()["error"]["code"] == "ENTITY_TOMBSTONED"
    repeated_create = post(setup, body(event_id="second-create"))
    assert repeated_create.status_code == 409
    assert repeated_create.json()["error"]["code"] == "ENTITY_TOMBSTONED"

    recreated_response = post(
        setup, mutation("recreate", deleted, event="recreate", title="New incarnation")
    )
    assert recreated_response.status_code == 202, recreated_response.text
    recreated = recreated_response.json()
    state = canonical(setup)
    assert state["lifecycle"] == "unpublished"
    assert state["incarnation_generation"] == 2
    assert state["incarnation"] != UUID(created["entity"]["incarnation"])
    assert state["head_revision"] == 3 and state["domain_revision"] == 2
    assert state["deletion_head_revision"] == 2
    assert state["metadata"] == {"title": "New incarnation"}

    stale_incarnation = post(
        setup, mutation("replace", deleted, event="old-incarnation", title="Stale")
    )
    assert stale_incarnation.status_code == 409
    assert stale_incarnation.json()["error"]["code"] == "INCARNATION_CONFLICT"
    assert recreated["entity"]["incarnation"] == str(state["incarnation"])


def test_delete_rolls_back_all_four_records(setup):
    created = post(setup).json()
    before = canonical(setup)
    from search_platform.canonical_acceptance.service import accept_item
    from search_platform.contracts.acceptance import ItemDelete
    from search_platform.tenancy.authentication import verify_bearer

    claims = verify_bearer(f"Bearer {setup['tokens'][0]}", setup["settings"])
    value = mutation("delete", created, event="rollback-delete")

    def fail(stage):
        if stage == "before_commit":
            raise RuntimeError("rollback")

    with pytest.raises(RuntimeError, match="rollback"):
        accept_item(
            setup["runtime"],
            claims,
            ItemDelete.model_validate(value),
            "rollback-delete",
            checkpoint=fail,
        )
    after = canonical(setup)
    assert after["lifecycle"] == before["lifecycle"]
    assert after["head_revision"] == before["head_revision"]
    with setup["admin"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.mutation_receipt WHERE event_id='rollback-delete'"
                )
            ).scalar_one()
            == 0
        )


def test_old_incarnation_work_is_superseded_and_new_incarnation_projects(projection):
    created = post(projection).json()
    deleted = post(projection, mutation("delete", created, event="delete")).json()
    recreated = post(
        projection, mutation("recreate", deleted, event="recreate", title="Current")
    ).json()

    states = []
    while work := claim_work(projection["worker"], projection["tenants"][0], "lifecycle"):
        process_claim(projection["worker"], work, projection["worker_settings"])
        states.append((work.incarnation, work.work_id))

    with projection["admin"].connect() as connection:
        outbox = (
            connection.execute(
                text(
                    "SELECT incarnation,state FROM platform.outbox WHERE tenant_id=:tenant "
                    "ORDER BY created_at"
                ),
                {"tenant": projection["tenants"][0]},
            )
            .mappings()
            .all()
        )
        materialized = (
            connection.execute(
                text("SELECT * FROM platform.item_materialization WHERE tenant_id=:tenant"),
                {"tenant": projection["tenants"][0]},
            )
            .mappings()
            .one()
        )
    assert [row["state"] for row in outbox] == ["superseded", "superseded", "completed"]
    assert materialized["incarnation"] == UUID(recreated["entity"]["incarnation"])
    assert materialized["source_head_revision"] == 3
    assert materialized["document"]["metadata"] == {"title": "Current"}
    assert states


def test_tombstone_index_document_has_no_title():
    incarnation = UUID("00000000-0000-0000-0000-000000000001")
    materialized = {
        "schema_version": "item-title-v1",
        "tenant_id": "tenant",
        "item_id": "item",
        "incarnation": str(incarnation),
        "lifecycle": "tombstoned",
        "metadata": {},
    }
    content_hash = "sha256:" + hashlib.sha256(canonical_json(materialized).encode()).hexdigest()
    indexed = convert(materialized, "tenant", "item", incarnation, 2, 2, content_hash)
    assert indexed["searchable"] is False
    assert "title" not in indexed


def test_delete_and_recreate_are_immediately_safe_for_public_search(indexing):
    tenant = indexing["tenants"][0]
    generation = searchable_generation(indexing, 0, [("same-item", "Lifecycle catalog")])
    assert get(indexing, 0, "lifecycle").json()["items"]
    with indexing["admin"].connect() as connection:
        row = (
            connection.execute(
                text("""SELECT incarnation,head_revision,domain_revision FROM platform.canonical_item
            WHERE tenant_id=:tenant AND item_id='same-item'"""),
                {"tenant": tenant},
            )
            .mappings()
            .one()
        )
    current = {
        "entity": {"incarnation": str(row["incarnation"])},
        "result": {
            "head_revision": row["head_revision"],
            "domain_revision": row["domain_revision"],
        },
    }
    deleted_response = post(indexing, mutation("delete", current, event="search-delete"))
    assert deleted_response.status_code == 202, deleted_response.text
    deleted = deleted_response.json()
    # The old OpenSearch document still exists, but canonical truth excludes it now.
    assert get(indexing, 0, "lifecycle").json() == {"items": []}

    work = claim_work(indexing["worker"], tenant, "delete-projection")
    assert work is not None
    complete_work(indexing["worker"], work, read_snapshot(indexing["worker"], work))
    index_work = claim_index(indexing["worker"], tenant, "delete-index")
    assert index_work is not None
    assert process_index(indexing["worker"], indexing["adapter"], index_work)
    indexing["adapter"].request("POST", f"/{index_name(generation)}/_refresh").raise_for_status()
    visibility_work = claim_visibility(indexing["worker"], tenant, "delete-visible")
    assert visibility_work is not None
    assert process_visibility(indexing["worker"], indexing["adapter"], visibility_work)
    assert get(indexing, 0, "lifecycle").json() == {"items": []}

    recreated_response = post(
        indexing,
        mutation("recreate", deleted, event="search-recreate", title="Recreated catalog"),
    )
    assert recreated_response.status_code == 202, recreated_response.text
    # Old-incarnation visibility cannot satisfy the unpublished new incarnation.
    assert get(indexing, 0, "lifecycle").json() == {"items": []}


def test_other_tenant_cannot_mutate_retained_item(setup):
    created = post(setup).json()
    response = post(
        setup,
        mutation("delete", created, event="cross-tenant"),
        token=setup["tokens"][1],
    )
    assert response.status_code in (403, 404)
    assert canonical(setup)["lifecycle"] == "unpublished"
