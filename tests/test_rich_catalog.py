"""Typed entity lifecycle, references, native ordering and durable fan-out."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_projection import projection as projection
from test_snapshot import auth

from search_platform.catalog.worker import claim, process
from search_platform.projection.store import claim_work, complete_work, read_snapshot


def send(f, kind="brand", id="brand", payload=None, **changes):
    value = {
        "event_id": str(uuid4()),
        "source_id": "source",
        "entity_type": kind,
        "entity_id": id,
        "operation": "create",
        "expected_head_revision": 0,
        "authority_generation": 1,
        "scope_epoch": 1,
        "payload": payload or {"type": kind, "name": id},
    }
    value.update(changes)
    if value["operation"] not in ("create", "replace", "recreate"):
        value["payload"] = None
    return f["client"].post("/v1/catalog/mutations", json=value, headers=auth(f))


def ref(result):
    return {"id": result["entity_id"], "incarnation": result["incarnation"]}


def test_model_brand_replace_preserves_existing_item_brand_model_consistency(setup):
    from test_mutation_lifecycle import mutation

    f = setup
    first = send(f, "brand", "first").json()
    second = send(f, "brand", "second").json()
    model = send(
        f, "model", "model", payload={"type": "model", "name": "model", "brand": ref(first)}
    ).json()
    created = post(
        f,
        body(
            payload={"title": "model item", "catalog": {"brand": ref(first), "model": ref(model)}}
        ),
    )
    assert created.status_code == 202, created.text
    changed = send(
        f,
        "model",
        "model",
        operation="replace",
        incarnation=model["incarnation"],
        expected_head_revision=1,
        payload={"type": "model", "name": "moved model", "brand": ref(second)},
    )
    assert changed.status_code == 409, changed.text
    assert changed.json()["error"]["code"] == "REFERENCE_INVALID"
    original = f["client"].get("/v1/catalog/model/model", headers=auth(f)).json()
    assert original["head_revision"] == 1 and original["payload"]["brand"] == ref(first)
    # A model-only item has no explicit conflicting brand association. Removing
    # the explicit brand through normal CAS permits the parent change.
    detached = post(
        f,
        mutation(
            "replace",
            created.json(),
            event="detach-brand",
            payload={"title": "model item", "catalog": {"model": ref(model)}},
        ),
    )
    assert detached.status_code == 202, detached.text
    assert (
        send(
            f,
            "model",
            "model",
            operation="replace",
            incarnation=model["incarnation"],
            expected_head_revision=1,
            payload={"type": "model", "name": "moved model", "brand": ref(second)},
        ).status_code
        == 202
    )


def test_category_taxonomy_replace_cannot_invalidate_existing_child_reference(setup):
    f = setup
    first = send(f, "taxonomy", "first").json()
    second = send(f, "taxonomy", "second").json()
    parent = send(
        f,
        "category",
        "parent",
        payload={"type": "category", "name": "parent", "taxonomy": ref(first)},
    ).json()
    child = send(
        f,
        "category",
        "child",
        payload={
            "type": "category",
            "name": "child",
            "taxonomy": ref(first),
            "parent": ref(parent),
        },
    ).json()
    changed = send(
        f,
        "category",
        "parent",
        operation="replace",
        incarnation=parent["incarnation"],
        expected_head_revision=1,
        payload={"type": "category", "name": "parent moved", "taxonomy": ref(second)},
    )
    assert changed.status_code == 409, changed.text
    assert changed.json()["error"]["code"] == "REFERENCE_TAXONOMY_CONFLICT"
    original = f["client"].get("/v1/catalog/category/parent", headers=auth(f)).json()
    assert original["head_revision"] == 1 and original["payload"]["taxonomy"] == ref(first)
    detached = send(
        f,
        "category",
        "child",
        operation="replace",
        incarnation=child["incarnation"],
        expected_head_revision=1,
        payload={"type": "category", "name": "child moved", "taxonomy": ref(second)},
    )
    assert detached.status_code == 202, detached.text
    assert (
        send(
            f,
            "category",
            "parent",
            operation="replace",
            incarnation=parent["incarnation"],
            expected_head_revision=1,
            payload={"type": "category", "name": "parent moved", "taxonomy": ref(second)},
        ).status_code
        == 202
    )


def test_category_reparent_validates_existing_descendant_depth_before_commit(setup):
    f = setup
    taxonomy = send(f, "taxonomy", "taxonomy").json()
    payload = {"type": "category", "name": "category", "taxonomy": ref(taxonomy)}
    ancestor = None
    for number in range(30):
        response = send(
            f,
            "category",
            "deep-" + str(number),
            payload={**payload, **({"parent": ref(ancestor)} if ancestor else {})},
        )
        assert response.status_code == 202, response.text
        ancestor = response.json()
    parent = send(f, "category", "parent", payload=payload).json()
    child = send(f, "category", "child", payload={**payload, "parent": ref(parent)}).json()
    assert (
        send(f, "category", "grandchild", payload={**payload, "parent": ref(child)}).status_code
        == 202
    )
    changed = send(
        f,
        "category",
        "parent",
        operation="replace",
        incarnation=parent["incarnation"],
        expected_head_revision=1,
        payload={**payload, "parent": ref(ancestor)},
    )
    assert changed.status_code == 413, changed.text
    assert changed.json()["error"]["code"] == "CATALOG_DEPTH_LIMIT"
    original = f["client"].get("/v1/catalog/category/parent", headers=auth(f)).json()
    assert original["head_revision"] == 1 and original["payload"]["parent"] is None
    # Moving the smaller branch admits a complete depth-32 chain. Detaching it
    # also makes the original parent a valid depth-31 leaf.
    assert (
        send(
            f,
            "category",
            "child",
            operation="replace",
            incarnation=child["incarnation"],
            expected_head_revision=1,
            payload={**payload, "parent": ref(ancestor)},
        ).status_code
        == 202
    )
    assert (
        send(
            f,
            "category",
            "parent",
            operation="replace",
            incarnation=parent["incarnation"],
            expected_head_revision=1,
            payload={**payload, "parent": ref(ancestor)},
        ).status_code
        == 202
    )


def visible(f, kind, id, result):
    r = send(
        f,
        kind,
        id,
        operation="set_visibility",
        payload=None,
        incarnation=result["incarnation"],
        expected_head_revision=result["head_revision"],
        active=True,
    )
    assert r.status_code == 202, r.text
    return r.json()


@pytest.mark.parametrize("kind", ["brand", "taxonomy", "group"])
def test_lifecycle_read_duplicate_patch_delete_recreate_and_rls(setup, kind):
    f = setup
    created = send(f, kind, event_id="original")
    assert created.status_code == 202, created.text
    value = created.json()
    assert send(f, kind, event_id="original").json()["duplicate"]
    path = f"/v1/catalog/{kind}/brand"
    assert f["client"].get(path, headers=auth(f)).status_code == 200
    assert f["client"].get(path, headers=auth(f, 1)).status_code == 404
    p = send(
        f,
        kind,
        payload=None,
        operation="patch",
        incarnation=value["incarnation"],
        expected_head_revision=1,
        changes={"name": "changed"},
        field_mask=["name"],
    )
    assert p.status_code == 202, p.text
    d = send(
        f,
        kind,
        payload=None,
        operation="delete",
        incarnation=value["incarnation"],
        expected_head_revision=2,
    )
    assert d.status_code == 202, d.text
    recreated = send(
        f, kind, operation="recreate", incarnation=value["incarnation"], expected_head_revision=3
    )
    assert recreated.status_code == 202, recreated.text
    assert recreated.json()["incarnation"] != value["incarnation"]


def test_incarnation_references_and_inventory_owner_conflicts(setup):
    f = setup
    brand = send(f).json()
    good = send(
        f, "model", "model", payload={"type": "model", "name": "model", "brand": ref(brand)}
    )
    assert good.status_code == 202, good.text
    bad = send(
        f,
        "model",
        "bad",
        payload={
            "type": "model",
            "name": "model",
            "brand": {"id": "brand", "incarnation": str(uuid4())},
        },
    )
    assert bad.status_code == 409
    accepted = post(f).json()
    until = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    inv = send(
        f,
        "inventory",
        "stock",
        payload={
            "type": "inventory",
            "seller_id": "red",
            "stock_state": "in_stock",
            "quantity": "5",
            "unit": "each",
            "verified_until": until,
        },
    )
    assert inv.status_code == 202, inv.text
    offer = send(
        f,
        "offer",
        "blue",
        payload={
            "type": "offer",
            "item": {"id": "same-item", "incarnation": accepted["entity"]["incarnation"]},
            "inventory": ref(inv.json()),
            "seller_id": "blue",
            "market": "US",
            "price_amount": 1200,
            "currency": "USD",
            "amount_scale": 2,
            "valid_until": until,
        },
    )
    assert offer.status_code == 409, offer.text


def test_native_source_version_order_and_cas_policy(setup):
    f = setup
    with f["admin"].begin() as c:
        c.execute(
            text(
                "INSERT INTO platform.catalog_ordering(tenant_id,source_id,entity_type,mode) VALUES(:t,'source','brand','native')"
            ),
            {"t": f["tenants"][0]},
        )
    assert send(f).status_code == 409
    created = send(f, mode="native", source_version=10)
    assert created.status_code == 202, created.text
    inc = created.json()["incarnation"]
    updated = send(f, operation="replace", incarnation=inc, mode="native", source_version=12)
    assert updated.status_code == 202, updated.text
    assert (
        send(f, operation="replace", incarnation=inc, mode="native", source_version=11).status_code
        == 409
    )


def drain_fanout(f, worker):
    for _ in range(200):
        work = claim(worker, f["tenants"][0])
        if work is None:
            return
        process(worker, work)
    raise AssertionError("fanout failed to converge")


def test_brand_update_refreshes_dependent_materialization_without_item_replace(projection):
    f = projection
    brand = visible(f, "brand", "brand", send(f).json())
    created = post(f, body(payload={"title": "item", "catalog": {"brand": ref(brand)}}))
    assert created.status_code == 202, created.text
    work = claim_work(f["worker"], f["tenants"][0], "projector")
    first = complete_work(f["worker"], work, read_snapshot(f["worker"], work))
    changed = send(
        f,
        operation="replace",
        incarnation=brand["incarnation"],
        expected_head_revision=2,
        payload={"type": "brand", "name": "renamed"},
    )
    assert changed.status_code == 202, changed.text
    drain_fanout(f, f["worker"])
    work = claim_work(f["worker"], f["tenants"][0], "projector")
    snapshot = read_snapshot(f["worker"], work)
    assert snapshot.catalog["brand_name"] == "renamed"
    assert complete_work(f["worker"], work, snapshot) > first


def test_native_item_ordering_rejects_stale_versions_and_preserves_domains(setup):
    f = setup
    with f["admin"].begin() as c:
        c.execute(
            text(
                "INSERT INTO platform.catalog_ordering(tenant_id,source_id,entity_type,mode) VALUES(:t,'source','item','native')"
            ),
            {"t": f["tenants"][0]},
        )
    created = post(f, body(ordering={"mode": "native", "source_version": 10}))
    assert created.status_code == 202, created.text
    inc = created.json()["entity"]["incarnation"]
    replaced = post(
        f,
        body(
            event_id="native-12",
            operation="replace",
            incarnation=inc,
            ordering={"mode": "native", "source_version": 12},
            payload={"title": "newer"},
        ),
    )
    assert replaced.status_code == 202, replaced.text
    stale = post(
        f,
        body(
            event_id="native-11",
            operation="replace",
            incarnation=inc,
            ordering={"mode": "native", "source_version": 11},
            payload={"title": "older"},
        ),
    )
    assert stale.status_code == 409, stale.text
    assert post(f, body(event_id="cas", operation="replace", incarnation=inc)).status_code == 409
    live = post(
        f,
        body(
            event_id="lifecycle",
            domain="lifecycle",
            operation="set_visibility",
            incarnation=inc,
            ordering={"mode": "native", "source_version": 1},
            payload={"active": True},
        ),
    )
    assert live.status_code == 202, live.text
    state = f["client"].get("/v1/canonical/entities/item/same-item", headers=auth(f)).json()
    assert state["domains"][0]["payload"]["title"] == "newer"
    assert state["lifecycle"] == "active"


def test_fanout_lease_takeover_rejects_stale_completion(projection):
    from search_platform.projection.store import LeaseLost

    f = projection
    assert send(f).status_code == 202
    old = claim(f["worker"], f["tenants"][0])
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.catalog_fanout SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:t"
            ),
            {"t": f["tenants"][0]},
        )
    new = claim(f["worker"], f["tenants"][0])
    with pytest.raises(LeaseLost):
        process(f["worker"], old)
    assert process(f["worker"], new)


@pytest.mark.parametrize("point", ["before_fanout_commit", "after_fanout_commit"])
def test_real_process_kill_fanout_commit_survives_restart(projection, point):
    from rich_crash_support import kill_at

    f = projection
    assert send(f).status_code == 202
    kill_at(f, "fanout", point)
    with f["admin"].connect() as c:
        state = c.execute(
            text("SELECT state FROM platform.catalog_fanout WHERE tenant_id=:t"),
            {"t": f["tenants"][0]},
        ).scalar_one()
    assert state == ("processing" if point == "before_fanout_commit" else "completed")
    if point == "before_fanout_commit":
        with f["admin"].begin() as c:
            c.execute(
                text(
                    "UPDATE platform.catalog_fanout SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:t"
                ),
                {"t": f["tenants"][0]},
            )
        new = claim(f["worker"], f["tenants"][0])
        assert process(f["worker"], new)
    assert claim(f["worker"], f["tenants"][0]) is None


def test_native_family_domains_equal_version_noop_and_conflicting_equal_version(setup):
    f = setup
    with f["admin"].begin() as c:
        c.execute(
            text(
                "INSERT INTO platform.catalog_ordering(tenant_id,source_id,entity_type,mode) VALUES(:t,'source','brand','native')"
            ),
            {"t": f["tenants"][0]},
        )
    created = send(f, mode="native", source_version=10).json()
    live = send(
        f,
        mode="native",
        source_version=1,
        operation="set_visibility",
        incarnation=created["incarnation"],
        active=True,
    )
    assert live.status_code == 202, live.text
    equal = send(
        f,
        mode="native",
        source_version=10,
        operation="replace",
        incarnation=created["incarnation"],
        event_id="equal",
    )
    assert equal.status_code == 202, equal.text
    assert equal.json()["semantic_noop"] and equal.json()["head_revision"] == 2
    assert send(
        f,
        mode="native",
        source_version=10,
        operation="replace",
        incarnation=created["incarnation"],
        event_id="equal",
    ).json()["duplicate"]
    wrong = send(
        f,
        mode="native",
        source_version=10,
        operation="replace",
        incarnation=created["incarnation"],
        payload={"type": "brand", "name": "different"},
    )
    assert wrong.status_code == 409
    assert (
        send(
            f,
            mode="native",
            source_version=11,
            operation="replace",
            incarnation=created["incarnation"],
        ).status_code
        == 202
    )


def test_native_item_equal_version_noop_does_not_advance_revision(setup):
    f = setup
    with f["admin"].begin() as c:
        c.execute(
            text(
                "INSERT INTO platform.catalog_ordering(tenant_id,source_id,entity_type,mode) VALUES(:t,'source','item','native')"
            ),
            {"t": f["tenants"][0]},
        )
    created = post(f, body(ordering={"mode": "native", "source_version": 10})).json()
    equal = post(
        f,
        body(
            event_id="equal",
            operation="replace",
            incarnation=created["entity"]["incarnation"],
            ordering={"mode": "native", "source_version": 10},
        ),
    )
    assert equal.status_code == 202, equal.text
    assert equal.json()["result"]["head_revision"] == 1
    assert post(
        f,
        body(
            event_id="equal",
            operation="replace",
            incarnation=created["entity"]["incarnation"],
            ordering={"mode": "native", "source_version": 10},
        ),
    ).json()["duplicate"]


@pytest.mark.parametrize("point", ["before_catalog_commit", "after_catalog_commit"])
def test_real_process_kill_catalog_receipt_and_fanout_enqueue_are_atomic(setup, point):
    from rich_crash_support import kill_at

    f = setup
    value = {
        "event_id": "crash",
        "source_id": "source",
        "entity_type": "brand",
        "entity_id": "brand",
        "operation": "create",
        "expected_head_revision": 0,
        "authority_generation": 1,
        "scope_epoch": 1,
        "payload": {"type": "brand", "name": "Brand"},
    }
    kill_at(f, "catalog", point, mutation=value)
    with f["admin"].connect() as c:
        counts = [
            c.execute(
                text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            for table in ("catalog_identity", "catalog_receipt", "catalog_fanout")
        ]
    assert counts == ([0, 0, 0] if point == "before_catalog_commit" else [1, 1, 1])
    response = f["client"].post("/v1/catalog/mutations", json=value, headers=auth(f))
    assert response.status_code == 202, response.text
    assert response.json()["duplicate"] == (point == "after_catalog_commit")


@pytest.mark.parametrize("kind", ["model", "category", "offer", "inventory"])
def test_dependent_family_complete_lifecycle_and_source_private_reads(setup, kind):
    f = setup
    until = "2099-01-01T00:00:00Z"
    if kind == "model":
        parent = send(f, "brand", "parent").json()
        payload = {"type": kind, "name": "model", "brand": ref(parent)}
        changes = {"name": "changed"}
    elif kind == "category":
        parent = send(f, "taxonomy", "parent").json()
        payload = {"type": kind, "name": "category", "taxonomy": ref(parent)}
        changes = {"name": "changed"}
    elif kind == "inventory":
        payload = {
            "type": kind,
            "seller_id": "seller",
            "stock_state": "in_stock",
            "quantity": "5",
            "unit": "each",
            "verified_until": until,
        }
        changes = {"quantity": "7"}
    else:
        item = post(f).json()
        payload = {
            "type": kind,
            "item": {"id": "same-item", "incarnation": item["entity"]["incarnation"]},
            "seller_id": "seller",
            "market": "US",
            "price_amount": 1000,
            "currency": "USD",
            "amount_scale": 2,
            "valid_until": until,
        }
        changes = {"price_amount": 1200}
    created = send(f, kind, "dependent", payload=payload, event_id="family-create")
    assert created.status_code == 202, created.text
    state = created.json()
    assert send(f, kind, "dependent", payload=payload, event_id="family-create").json()["duplicate"]
    path = "/v1/catalog/" + kind + "/dependent"
    assert f["client"].get(path, headers=auth(f, 1)).status_code == 404
    assert (
        f["client"].get(path, headers={"Authorization": "Bearer " + f["other"]}).status_code == 404
    )
    patched = send(
        f,
        kind,
        "dependent",
        operation="patch",
        incarnation=state["incarnation"],
        expected_head_revision=1,
        changes=changes,
        field_mask=list(changes),
    )
    assert patched.status_code == 202, patched.text
    replaced = send(
        f,
        kind,
        "dependent",
        operation="replace",
        incarnation=state["incarnation"],
        expected_head_revision=2,
        payload=payload,
    )
    assert replaced.status_code == 202, replaced.text
    published = visible(f, kind, "dependent", replaced.json())
    assert published["lifecycle"] == "active"
    deleted = send(
        f,
        kind,
        "dependent",
        operation="delete",
        incarnation=state["incarnation"],
        expected_head_revision=4,
    )
    assert deleted.status_code == 202, deleted.text
    assert f["client"].get(path, headers=auth(f)).json()["lifecycle"] == "tombstoned"
    recreated = send(
        f,
        kind,
        "dependent",
        operation="recreate",
        incarnation=state["incarnation"],
        expected_head_revision=5,
        payload=payload,
    )
    assert recreated.status_code == 202, recreated.text
    assert recreated.json()["incarnation"] != state["incarnation"]
    assert (
        send(
            f,
            kind,
            "dependent",
            operation="replace",
            incarnation=state["incarnation"],
            expected_head_revision=6,
            payload=payload,
        ).status_code
        == 409
    )


def test_reference_change_between_read_and_projection_commit_is_fenced(projection):
    from search_platform.projection.store import ProjectionFailure
    from search_platform.projection.worker import process_claim

    f = projection
    parent = visible(f, "brand", "brand", send(f).json())
    accepted = post(f, body(payload={"title": "dependent", "catalog": {"brand": ref(parent)}}))
    assert accepted.status_code == 202, accepted.text
    work = claim_work(f["worker"], f["tenants"][0], "reference-race")
    snapshot = read_snapshot(f["worker"], work)
    changed = send(
        f,
        operation="replace",
        incarnation=parent["incarnation"],
        expected_head_revision=2,
        payload={"type": "brand", "name": "new parent"},
    )
    assert changed.status_code == 202, changed.text
    with pytest.raises(ProjectionFailure, match="DEPENDENCIES_CHANGED"):
        complete_work(f["worker"], work, snapshot)
    assert process_claim(f["worker"], work, f["worker_settings"])
