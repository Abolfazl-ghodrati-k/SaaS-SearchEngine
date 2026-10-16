"""Derived lookup keys must track canonical references and remain tenant private."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_projection import projection as projection
from test_rich_catalog import send, visible
from test_snapshot import auth

from search_platform.catalog.projection import assemble
from search_platform.projection.store import worker_transaction
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def test_generated_offer_lookup_tracks_reference_lifecycle_and_cannot_be_overridden(projection):
    f = projection
    items = {}
    for identifier in ("first", "second"):
        response = post(f, body(event_id=identifier, entity={"type": "item", "id": identifier}))
        assert response.status_code == 202, response.text
        items[identifier] = response.json()["entity"]
    payload = {
        "type": "offer",
        "item": {"id": "first", "incarnation": items["first"]["incarnation"]},
        "seller_id": "seller",
        "market": "US",
        "price_amount": 1200,
        "currency": "USD",
        "amount_scale": 2,
        "valid_until": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
    }
    created = send(f, "offer", "offer", payload=payload)
    assert created.status_code == 202, created.text
    live = visible(f, "offer", "offer", created.json())

    def assembled(identifier):
        with worker_transaction(f["worker"], f["tenants"][0]) as c:
            item = (
                c.execute(
                    text(
                        "SELECT * FROM platform.canonical_item WHERE tenant_id=:t AND item_id=:id"
                    ),
                    {"t": f["tenants"][0], "id": identifier},
                )
                .mappings()
                .one()
            )
            return assemble(c, item)

    assert len(assembled("first")["offers"]) == 1
    assert not assembled("second").get("offers", [])
    changed = send(
        f,
        "offer",
        "offer",
        operation="replace",
        incarnation=live["incarnation"],
        expected_head_revision=live["head_revision"],
        payload={
            **payload,
            "item": {"id": "second", "incarnation": items["second"]["incarnation"]},
        },
    )
    assert changed.status_code == 409, changed.text
    assert changed.json()["error"]["code"] == "INCARNATION_ASSOCIATION_CONFLICT"
    assert len(assembled("first")["offers"]) == 1
    assert not assembled("second").get("offers", [])
    deleted = send(
        f,
        "offer",
        "offer",
        operation="delete",
        incarnation=live["incarnation"],
        expected_head_revision=live["head_revision"],
    )
    assert deleted.status_code == 202, deleted.text
    recreated = send(
        f,
        "offer",
        "offer",
        operation="recreate",
        incarnation=deleted.json()["incarnation"],
        expected_head_revision=deleted.json()["head_revision"],
        payload={
            **payload,
            "item": {"id": "second", "incarnation": items["second"]["incarnation"]},
        },
    )
    assert recreated.status_code == 202, recreated.text
    assert recreated.json()["incarnation"] != live["incarnation"]
    visible(f, "offer", "offer", recreated.json())
    assert not assembled("first").get("offers", [])
    assert len(assembled("second")["offers"]) == 1
    response = f["client"].get("/v1/catalog/offer/offer", headers=auth(f))
    assert response.status_code == 200
    assert response.json()["payload"]["item"]["id"] == "second"
    assert "item_id_lookup" not in response.json()["payload"]
    assert "item_incarnation_lookup" not in response.json()["payload"]
    own = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    with authenticated_transaction(f["runtime"], own) as (c, context):
        row = c.execute(
            text(
                "SELECT item_id_lookup,item_incarnation_lookup FROM platform.catalog_offer WHERE tenant_id=:t AND entity_id='offer'"
            ),
            {"t": context.tenant_id},
        ).one()
        assert row.item_id_lookup == "second"
        assert row.item_incarnation_lookup == items["second"]["incarnation"]
    with pytest.raises(DBAPIError, match="generated column"):
        with authenticated_transaction(f["runtime"], own) as (c, context):
            c.execute(
                text(
                    "UPDATE platform.catalog_offer SET item_id_lookup='forged' WHERE tenant_id=:t"
                ),
                {"t": context.tenant_id},
            )
    foreign = verify_bearer("Bearer " + f["tokens"][1], f["settings"])
    with authenticated_transaction(f["runtime"], foreign) as (c, _):
        assert not c.execute(
            text("SELECT item_id_lookup FROM platform.catalog_offer WHERE item_id_lookup='second'")
        ).all()
    with worker_transaction(f["worker"], f["tenants"][1]) as c:
        assert not c.execute(
            text("SELECT item_id_lookup FROM platform.catalog_offer WHERE item_id_lookup='second'")
        ).all()
