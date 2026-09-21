from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_mutation_lifecycle import mutation
from test_snapshot import item as snapshot_item
from test_snapshot import snapshot_setup as snapshot_setup_fixture
from test_snapshot_apply import apply_setup as apply_setup_fixture
from test_snapshot_apply import drain, ready, request

from search_platform.main import app

setup = setup_fixture
snapshot_setup = snapshot_setup_fixture
apply_setup = apply_setup_fixture


def auth(fixture, index=0, token=None):
    return {"Authorization": f"Bearer {token or fixture['tokens'][index]}"}


def entity(fixture, item_id="same-item", index=0, token=None):
    return fixture["client"].get(
        f"/v1/canonical/entities/item/{item_id}", headers=auth(fixture, index, token)
    )


def scope(fixture, index=0, token=None):
    return fixture["client"].get(
        "/v1/canonical/scopes/items/checkpoint", headers=auth(fixture, index, token)
    )


def replace_from_state(fixture, state, event, title):
    return post(
        fixture,
        body(
            event_id=event,
            operation="replace",
            incarnation=state["entity"]["incarnation"],
            ordering={
                "mode": "platform_cas",
                "expected_head_revision": state["head_revision"],
                "expected_domain_revision": state["domains"][0]["revision"],
            },
            payload={"title": title},
        ),
    )


def test_authorized_entity_and_scope_recover_current_cas_basis(setup):
    created = post(setup).json()
    response = entity(setup)
    assert response.status_code == 200
    assert response.json() == {
        "tenant_id": setup["tenants"][0],
        "source_id": "source",
        "entity": {
            "type": "item",
            "id": "same-item",
            "incarnation": created["entity"]["incarnation"],
        },
        "lifecycle": "unpublished",
        "head_revision": 1,
        "domains": [
            {
                "domain": "metadata",
                "revision": 1,
                "state": "present",
                "payload": {"title": "A canonical item"},
            }
        ],
        "scope": {
            "scope_id": "items",
            "authority_generation": 1,
            "scope_epoch": 1,
            "mutation_revision": 1,
        },
    }
    checkpoint = scope(setup)
    assert checkpoint.status_code == 200
    assert checkpoint.json() == {
        "tenant_id": setup["tenants"][0],
        "source_id": "source",
        "scope_id": "items",
        "entity_type": "item",
        "domain": "metadata",
        "lifecycle_allowed": True,
        "authority_generation": 1,
        "scope_epoch": 1,
        "mutation_revision": 1,
    }


def test_missing_and_inaccessible_entities_share_non_disclosing_result(setup):
    post(setup)
    foreign = entity(setup, token=setup["other"])
    missing = entity(setup, "missing", token=setup["other"])
    assert foreign.status_code == missing.status_code == 404
    for response in (foreign, missing):
        error = response.json()["error"]
        assert error["code"] == "RESOURCE_NOT_FOUND"
        assert error["message"] == "Canonical entity not found."
        assert error["details"] == {}
    foreign_scope = scope(setup, token=setup["other"])
    assert foreign_scope.status_code == 404
    assert foreign_scope.json()["error"]["code"] == "RESOURCE_NOT_FOUND"


def test_overlapping_entity_and_scope_ids_are_tenant_isolated(setup):
    first = post(setup, body(payload={"title": "First tenant"})).json()
    second = post(
        setup,
        body(payload={"title": "Second tenant"}),
        token=setup["tokens"][1],
    ).json()
    first_read = entity(setup).json()
    second_read = entity(setup, index=1).json()
    assert first_read["tenant_id"] == setup["tenants"][0]
    assert second_read["tenant_id"] == setup["tenants"][1]
    assert first_read["domains"][0]["payload"] == {"title": "First tenant"}
    assert second_read["domains"][0]["payload"] == {"title": "Second tenant"}
    assert first_read["entity"]["incarnation"] == first["entity"]["incarnation"]
    assert second_read["entity"]["incarnation"] == second["entity"]["incarnation"]
    assert first_read["entity"]["incarnation"] != second_read["entity"]["incarnation"]
    assert scope(setup).json()["tenant_id"] == setup["tenants"][0]
    assert scope(setup, index=1).json()["tenant_id"] == setup["tenants"][1]


def test_delete_and_recreate_reads_preserve_incarnation_fence(setup):
    created = post(setup).json()
    deleted_response = post(setup, mutation("delete", created, event="recovery-delete"))
    assert deleted_response.status_code == 202
    deleted = deleted_response.json()
    tombstone = entity(setup).json()
    assert tombstone["lifecycle"] == "tombstoned"
    assert tombstone["entity"]["incarnation"] == created["entity"]["incarnation"]
    assert tombstone["head_revision"] == 2
    assert tombstone["domains"] == [
        {"domain": "metadata", "revision": 1, "state": "cleared", "payload": None}
    ]

    recreated_response = post(
        setup,
        mutation("recreate", deleted, event="recovery-recreate", title="Recreated"),
    )
    assert recreated_response.status_code == 202
    current = entity(setup).json()
    assert current["lifecycle"] == "unpublished"
    assert current["head_revision"] == 3
    assert current["domains"][0]["revision"] == 2
    assert current["entity"]["incarnation"] != tombstone["entity"]["incarnation"]

    stale = post(
        setup,
        mutation("replace", deleted, event="old-incarnation", title="Must not apply"),
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "INCARNATION_CONFLICT"
    assert entity(setup).json()["domains"][0]["payload"] == {"title": "Recreated"}


def test_revision_conflict_guides_reread_and_recomputed_mutation(setup):
    created = post(setup).json()
    competing = post(
        setup,
        mutation("replace", created, event="competing", title="Competing writer"),
    )
    assert competing.status_code == 202

    stale = post(
        setup,
        mutation("replace", created, event="stale-source-view", title="Stale source payload"),
    )
    assert stale.status_code == 409
    error = stale.json()["error"]
    assert error["code"] == "REVISION_CONFLICT"
    assert error["details"] == {
        "expected_head_revision": 1,
        "current_head_revision": 2,
        "expected_domain_revision": 1,
        "current_domain_revision": 2,
    }
    after_conflict = entity(setup).json()
    assert after_conflict["domains"][0]["payload"] == {"title": "Competing writer"}
    assert after_conflict["head_revision"] == 2

    # Recovery uses a fresh authoritative value and public canonical reread. The
    # server neither retries nor makes the rejected stale payload current.
    rebased = replace_from_state(setup, after_conflict, "rebased-current-source", "Fresh source")
    assert rebased.status_code == 202
    assert rebased.json()["result"] == {
        "head_revision": 3,
        "domain_revision": 3,
        "projection_revision": None,
        "scope_epoch": 1,
    }
    assert entity(setup).json()["domains"][0]["payload"] == {"title": "Fresh source"}


def test_local_state_loss_recovers_only_from_public_reads(setup):
    created = post(setup).json()
    updated = post(setup, mutation("replace", created, event="before-restart", title="Current"))
    assert updated.status_code == 202
    del created, updated

    recovered_entity = entity(setup).json()
    recovered_scope = scope(setup).json()
    assert recovered_entity["head_revision"] == 2
    assert recovered_entity["domains"][0]["revision"] == 2
    assert recovered_entity["domains"][0]["payload"] == {"title": "Current"}
    assert recovered_scope["mutation_revision"] == 2
    resumed = replace_from_state(setup, recovered_entity, "after-restart", "Resumed")
    assert resumed.status_code == 202


def test_snapshot_apply_results_are_recoverable_from_public_reads(apply_setup):
    ready(apply_setup, [snapshot_item("snapshot-item", "From snapshot")])
    assert request(apply_setup).status_code == 202
    drain(apply_setup)
    first = entity(apply_setup, "snapshot-item").json()
    assert first["head_revision"] == 1
    assert first["domains"][0]["payload"] == {"title": "From snapshot"}
    assert first["scope"]["mutation_revision"] == 1
    assert scope(apply_setup).json()["mutation_revision"] == 1

    ready(
        apply_setup,
        [snapshot_item("snapshot-item", "Updated snapshot")],
        snapshot="snapshot-2",
    )
    assert request(apply_setup, snapshot="snapshot-2").status_code == 202
    drain(apply_setup)
    second = entity(apply_setup, "snapshot-item").json()
    assert second["entity"]["incarnation"] == first["entity"]["incarnation"]
    assert second["head_revision"] == 2
    assert second["domains"][0]["revision"] == 2
    assert second["domains"][0]["payload"] == {"title": "Updated snapshot"}
    assert scope(apply_setup).json()["mutation_revision"] == 2


def test_recovery_tables_force_rls_for_non_bypass_runtime_roles(setup):
    with setup["admin"].connect() as connection:
        tables = dict(
            connection.execute(
                text("""SELECT relname,relforcerowsecurity FROM pg_class
                  JOIN pg_namespace ON pg_namespace.oid=pg_class.relnamespace
                  WHERE nspname='platform' AND relname IN ('canonical_item','ownership_scope')""")
            ).all()
        )
        roles = dict(
            connection.execute(
                text("""SELECT rolname,rolbypassrls FROM pg_roles
                  WHERE rolname IN ('search_app','search_worker')""")
            ).all()
        )
    assert tables == {"canonical_item": True, "ownership_scope": True}
    assert roles == {"search_app": False, "search_worker": False}


def test_openapi_exposes_frozen_recovery_routes_and_conflict_envelope():
    specification = app.openapi()
    paths = specification["paths"]
    entity_get = paths["/v1/canonical/entities/{type}/{id}"]["get"]
    scope_get = paths["/v1/canonical/scopes/{scope_id}/checkpoint"]["get"]
    assert entity_get["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/CanonicalEntityState"
    }
    assert scope_get["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/CanonicalScopeCheckpoint"
    }
    conflict = paths["/v1/canonical/mutations"]["post"]["responses"]["409"]
    assert conflict["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorResponse"
    }
    details = specification["components"]["schemas"]["ErrorDetail"]["properties"]["details"]
    assert details["type"] == "object"
