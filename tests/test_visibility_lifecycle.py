from generation_test_support import prepare_legacy_fixture as prepare
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_indexing import delete_fixture_indexes
from test_indexing import indexing as indexing_fixture
from test_projection import projection as projection_fixture
from test_search import get

from search_platform.indexing.document import index_name
from search_platform.indexing.generations import create, seed
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim as claim_visibility
from search_platform.indexing.visibility import process as process_visibility
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.projection.store import claim_work, complete_work, read_snapshot

setup = setup_fixture
projection = projection_fixture
indexing = indexing_fixture


def visibility(accepted, active, event, **changes):
    value = body(
        event_id=event,
        domain="lifecycle",
        operation="set_visibility",
        incarnation=accepted["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": accepted["result"]["head_revision"],
            "expected_domain_revision": accepted["result"]["domain_revision"],
        },
        payload={"active": active},
    )
    value.update(changes)
    return value


def canonical(fixture, tenant_index=0):
    with fixture["admin"].connect() as connection:
        return (
            connection.execute(
                text("SELECT * FROM platform.canonical_item WHERE tenant_id=:tenant"),
                {"tenant": fixture["tenants"][tenant_index]},
            )
            .mappings()
            .one()
        )


def recover(fixture, tenant_index=0):
    return fixture["client"].get(
        "/v1/canonical/entities/item/same-item",
        headers={"Authorization": f"Bearer {fixture['tokens'][tenant_index]}"},
    )


def drain_projection(fixture, tenant):
    while work := claim_work(fixture["worker"], tenant, "visibility-projection"):
        complete_work(fixture["worker"], work, read_snapshot(fixture["worker"], work))


def drain_index(fixture, tenant):
    while work := claim_index(fixture["worker"], tenant, "visibility-index"):
        assert process_index(fixture["worker"], fixture["adapter"], work)


def refresh_and_ack(fixture, tenant, generation):
    fixture["adapter"].request("POST", f"/{index_name(generation)}/_refresh").raise_for_status()
    while work := claim_visibility(fixture["worker"], tenant, "visibility-proof"):
        assert process_visibility(fixture["worker"], fixture["adapter"], work)


def test_bidirectional_visibility_preserves_entity_and_metadata(setup):
    created = post(setup).json()
    activated_response = post(setup, visibility(created, True, "activate"))
    assert activated_response.status_code == 202, activated_response.text
    activated = activated_response.json()
    unpublished_response = post(setup, visibility(activated, False, "unpublish"))
    assert unpublished_response.status_code == 202, unpublished_response.text
    unpublished = unpublished_response.json()
    republished_response = post(setup, visibility(unpublished, True, "republish"))
    assert republished_response.status_code == 202, republished_response.text
    republished = republished_response.json()

    state = canonical(setup)
    assert state["lifecycle"] == "active"
    assert state["metadata"] == {"title": "A canonical item"}
    assert state["deleted_at"] is None and state["deletion_head_revision"] == 0
    assert state["incarnation_generation"] == 1
    assert {
        result["entity"]["incarnation"] for result in (created, activated, unpublished, republished)
    } == {created["entity"]["incarnation"]}
    assert [
        result["result"]["head_revision"]
        for result in (created, activated, unpublished, republished)
    ] == [1, 2, 3, 4]
    assert [
        result["result"]["domain_revision"]
        for result in (created, activated, unpublished, republished)
    ] == [1, 1, 1, 1]


def test_visibility_idempotency_conflict_and_noop_do_not_advance(setup):
    created = post(setup).json()
    request = visibility(created, True, "activate")
    first = post(setup, request)
    assert first.status_code == 202
    retry = post(setup, request)
    assert retry.status_code == 200 and retry.json() == {**first.json(), "duplicate": True}
    conflict = post(setup, {**request, "payload": {"active": False}})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    noop = post(setup, visibility(first.json(), True, "already-active"))
    assert noop.status_code == 409 and noop.json()["error"]["code"] == "REVISION_CONFLICT"
    assert canonical(setup)["head_revision"] == 2


def test_stale_visibility_cas_is_rejected_with_public_recovery_basis(setup):
    created = post(setup).json()
    stale = visibility(created, True, "stale-activate")
    activated = post(setup, visibility(created, True, "activate")).json()
    rejected = post(setup, stale)
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "REVISION_CONFLICT"
    assert rejected.json()["error"]["details"] == {
        "expected_head_revision": 1,
        "current_head_revision": 2,
        "expected_domain_revision": 1,
        "current_domain_revision": 1,
    }
    state = recover(setup)
    assert state.status_code == 200
    assert state.json()["lifecycle"] == "active"
    assert state.json()["head_revision"] == activated["result"]["head_revision"]


def test_tombstone_and_previous_incarnation_cannot_be_published(setup):
    created = post(setup).json()
    activated = post(setup, visibility(created, True, "activate")).json()
    delete = body(
        event_id="delete",
        operation="delete",
        incarnation=activated["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": activated["result"]["head_revision"],
            "expected_domain_revision": activated["result"]["domain_revision"],
        },
    )
    delete.pop("payload")
    deleted = post(setup, delete).json()
    tombstone = post(setup, visibility(deleted, True, "publish-tombstone"))
    assert tombstone.status_code == 409
    assert tombstone.json()["error"]["code"] == "ENTITY_TOMBSTONED"

    recreate = body(
        event_id="recreate",
        operation="recreate",
        incarnation=deleted["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": deleted["result"]["head_revision"],
            "expected_domain_revision": deleted["result"]["domain_revision"],
        },
        payload={"title": "new incarnation"},
    )
    recreated = post(setup, recreate).json()
    stale = post(
        setup,
        visibility(
            deleted,
            True,
            "old-incarnation",
            ordering={
                "mode": "platform_cas",
                "expected_head_revision": recreated["result"]["head_revision"],
                "expected_domain_revision": recreated["result"]["domain_revision"],
            },
        ),
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "INCARNATION_CONFLICT"
    assert canonical(setup)["lifecycle"] == "unpublished"


def test_visibility_authorization_and_overlapping_tenant_identity(setup):
    first = post(setup).json()
    second_response = post(setup, token=setup["tokens"][1])
    assert second_response.status_code == 202
    second = second_response.json()
    wrong_authority = post(
        setup, visibility(first, True, "wrong-authority", authority_generation=2)
    )
    assert wrong_authority.status_code == 403
    wrong_scope = post(setup, visibility(first, True, "wrong-scope", scope_epoch=2))
    assert wrong_scope.status_code == 409
    assert (
        post(setup, visibility(first, True, "unauthorized"), token=setup["other"]).status_code
        == 403
    )
    assert post(
        setup, visibility(first, True, "cross-tenant"), token=setup["tokens"][1]
    ).status_code in (
        403,
        404,
        409,
    )
    own = post(setup, visibility(second, True, "tenant-b-active"), token=setup["tokens"][1])
    assert own.status_code == 202
    assert canonical(setup, 0)["lifecycle"] == "unpublished"
    assert canonical(setup, 1)["lifecycle"] == "active"


def test_metadata_mutation_while_unpublished_does_not_publish(setup):
    created = post(setup).json()
    replaced = body(
        event_id="replace-hidden",
        operation="replace",
        incarnation=created["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": 1,
            "expected_domain_revision": 1,
        },
        payload={"title": "current hidden metadata"},
    )
    response = post(setup, replaced)
    assert response.status_code == 202
    assert canonical(setup)["lifecycle"] == "unpublished"
    assert canonical(setup)["metadata"] == {"title": "current hidden metadata"}


def test_unpublish_fences_late_index_work_and_republish_uses_current_state(indexing):
    tenant = indexing["tenants"][0]
    created = post(indexing).json()
    active = post(indexing, visibility(created, True, "activate")).json()
    drain_projection(indexing, tenant)
    generation = create(indexing["admin"], tenant)
    prepare(indexing["worker"], indexing["adapter"], tenant, generation)
    seed(indexing["worker"], tenant, generation)
    drain_index(indexing, tenant)
    refresh_and_ack(indexing, tenant, generation)
    from generation_test_support import activate_legacy_fixture

    activate_legacy_fixture(indexing["admin"], tenant, generation)
    assert get(indexing, 0, "canonical").json()["items"]

    replacement = body(
        event_id="new-metadata",
        operation="replace",
        incarnation=active["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": active["result"]["head_revision"],
            "expected_domain_revision": active["result"]["domain_revision"],
        },
        payload={"title": "Current republished title"},
    )
    replaced = post(indexing, replacement).json()
    drain_projection(indexing, tenant)
    late_active_work = claim_index(indexing["worker"], tenant, "late-active-index")
    assert late_active_work is not None
    unpublished_response = post(indexing, visibility(replaced, False, "unpublish"))
    assert unpublished_response.status_code == 202
    unpublished = unpublished_response.json()
    assert get(indexing, 0, "current").json() == {"items": []}
    assert process_index(indexing["worker"], indexing["adapter"], late_active_work)
    refresh_and_ack(indexing, tenant, generation)
    assert get(indexing, 0, "current").json() == {"items": []}

    drain_projection(indexing, tenant)
    drain_index(indexing, tenant)
    refresh_and_ack(indexing, tenant, generation)
    receipt = indexing["client"].get(
        unpublished["progress_url"],
        headers={"Authorization": f"Bearer {indexing['tokens'][0]}"},
    )
    assert receipt.json()["indexing"]["status"] == "indexed"
    assert receipt.json()["indexing"]["visible_at"] is None

    republished = post(indexing, visibility(unpublished, True, "republish"))
    assert republished.status_code == 202
    drain_projection(indexing, tenant)
    drain_index(indexing, tenant)
    refresh_and_ack(indexing, tenant, generation)
    assert get(indexing, 0, "republished").json() == {
        "items": [{"item_id": "same-item", "title": "Current republished title"}]
    }


def test_openapi_exposes_frozen_visibility_mutation(setup):
    schema = setup["client"].get("/openapi.json").json()
    operation = schema["paths"]["/v1/canonical/mutations"]["post"]
    request_schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert any(member["$ref"].endswith("/ItemSetVisibility") for member in request_schema["oneOf"])
    visibility_schema = schema["components"]["schemas"]["ItemSetVisibility"]
    assert visibility_schema["properties"]["operation"]["const"] == "set_visibility"
    assert visibility_schema["properties"]["domain"]["const"] == "lifecycle"
    payload_ref = visibility_schema["properties"]["payload"]["$ref"]
    assert payload_ref.endswith("/ItemVisibility")
    assert (
        schema["components"]["schemas"]["ItemVisibility"]["properties"]["active"]["type"]
        == "boolean"
    )


def test_opensearch_wipe_rebuild_keeps_unpublished_item_hidden(indexing):
    tenant = indexing["tenants"][0]
    created = post(indexing).json()
    active = post(indexing, visibility(created, True, "wipe-active")).json()
    drain_projection(indexing, tenant)
    old = create(indexing["admin"], tenant)
    prepare(indexing["worker"], indexing["adapter"], tenant, old)
    seed(indexing["worker"], tenant, old)
    drain_index(indexing, tenant)
    refresh_and_ack(indexing, tenant, old)
    from generation_test_support import activate_legacy_fixture

    activate_legacy_fixture(indexing["admin"], tenant, old)
    assert get(indexing, 0, "canonical").json()["items"]

    unpublished = post(indexing, visibility(active, False, "wipe-unpublish"))
    assert unpublished.status_code == 202
    drain_projection(indexing, tenant)
    drain_index(indexing, tenant)
    refresh_and_ack(indexing, tenant, old)
    assert get(indexing, 0, "canonical").json() == {"items": []}

    delete_fixture_indexes(indexing["adapter"], [old])
    rebuilt = create(indexing["admin"], tenant)
    prepare(indexing["worker"], indexing["adapter"], tenant, rebuilt)
    seed(indexing["worker"], tenant, rebuilt)
    drain_index(indexing, tenant)
    refresh_and_ack(indexing, tenant, rebuilt)
    activate_legacy_fixture(indexing["admin"], tenant, rebuilt)
    assert get(indexing, 0, "canonical").json() == {"items": []}
    document = indexing["adapter"].get(rebuilt, tenant, "same-item")["_source"]
    assert document["lifecycle"] == "unpublished" and document["searchable"] is False


def test_opensearch_outage_does_not_block_authoritative_visibility_commit(indexing, monkeypatch):
    created = post(indexing).json()

    def unavailable():
        raise EngineFailure("ENGINE_UNAVAILABLE")

    monkeypatch.setattr(indexing["adapter"], "ready", unavailable)
    activated = post(indexing, visibility(created, True, "outage-active"))
    assert activated.status_code == 202
    unpublished = post(indexing, visibility(activated.json(), False, "outage-unpublished"))
    assert unpublished.status_code == 202
    assert canonical(indexing)["lifecycle"] == "unpublished"
