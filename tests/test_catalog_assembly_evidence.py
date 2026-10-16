"""Assembly reuse must stay local to one canonical snapshot construction."""

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_projection import projection as projection
from test_rich_catalog import send, visible
from test_rich_profile_search import rich

from search_platform.catalog.projection import assemble
from search_platform.projection.store import worker_transaction


def assembled(f):
    with worker_transaction(f["worker"], f["tenants"][0]) as c:
        item = (
            c.execute(
                text(
                    "SELECT * FROM platform.canonical_item WHERE tenant_id=:tenant AND item_id='a'"
                ),
                {"tenant": f["tenants"][0]},
            )
            .mappings()
            .one()
        )
        return assemble(c, item)


@pytest.mark.parametrize("kind", ["inventory", "offer"])
def test_prefetched_offer_and_inventory_changes_remain_canonical(indexing, monkeypatch, kind):
    f = indexing
    rich(f, monkeypatch)
    first = assembled(f)
    response = f["client"].get(
        f"/v1/catalog/{kind}/blue", headers={"Authorization": "Bearer " + f["tokens"][0]}
    )
    assert response.status_code == 200, response.text
    prior = response.json()
    field, expected = ("quantity", "7") if kind == "inventory" else ("price_amount", 1300)
    changed = send(
        f,
        kind,
        "blue",
        operation="replace",
        incarnation=prior["incarnation"],
        expected_head_revision=prior["head_revision"],
        payload={**prior["payload"], field: expected},
    )
    assert changed.status_code == 202, changed.text
    second = assembled(f)
    before = next(o for o in first["offers"] if o["offer_id"] == "blue")
    after = next(o for o in second["offers"] if o["offer_id"] == "blue")
    assert before[field] != after[field] == expected
    dependency = next(d for d in second["dependencies"] if d["type"] == kind and d["id"] == "blue")
    assert dependency["head"] == changed.json()["head_revision"]


def test_prefetched_offer_preserves_optional_inventory(indexing, monkeypatch):
    f = indexing
    rich(f, monkeypatch)
    prior = (
        f["client"]
        .get("/v1/catalog/offer/blue", headers={"Authorization": "Bearer " + f["tokens"][0]})
        .json()
    )
    created = send(f, "offer", "without-inventory", payload={**prior["payload"], "inventory": None})
    assert created.status_code == 202, created.text
    visible(f, "offer", "without-inventory", created.json())
    result = assembled(f)
    offer = next(o for o in result["offers"] if o["offer_id"] == "without-inventory")
    assert offer["stock_state"] == "unknown" and "inventory_id" not in offer
    assert any(
        d["type"] == "offer" and d["id"] == "without-inventory" for d in result["dependencies"]
    )


def test_assembly_observes_reference_changes_between_calls(indexing, monkeypatch):
    f = indexing
    _, brand = rich(f, monkeypatch)

    def assembled():
        with worker_transaction(f["worker"], f["tenants"][0]) as c:
            item = (
                c.execute(
                    text(
                        "SELECT * FROM platform.canonical_item WHERE tenant_id=:tenant AND item_id='a'"
                    ),
                    {"tenant": f["tenants"][0]},
                )
                .mappings()
                .one()
            )
            return assemble(c, item)

    first = assembled()
    response = send(
        f,
        "brand",
        "brand",
        operation="replace",
        incarnation=brand["incarnation"],
        expected_head_revision=brand["head_revision"],
        payload={"type": "brand", "name": "Changed brand"},
    )
    assert response.status_code == 202, response.text
    second = assembled()
    assert first["brand_name"] == "brand" and second["brand_name"] == "Changed brand"
    before = next(d for d in first["dependencies"] if d["type"] == "brand")
    after = next(d for d in second["dependencies"] if d["type"] == "brand")
    assert before["head"] + 1 == after["head"] == response.json()["head_revision"]
    assert before["incarnation"] == after["incarnation"]
