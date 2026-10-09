"""Exact typed attributes, fulfillment constraints, metrics and pinned profile parity."""

from uuid import UUID

import test_profile_search as profiles
import test_rich_profile_search as rich_profiles
from test_acceptance import post
from test_acceptance import setup as setup
from test_capability_parity import converge_item
from test_indexing import indexing as indexing
from test_lexical_registry import field
from test_mutation_lifecycle import mutation
from test_projection import projection as projection
from test_rich_catalog import drain_fanout, send
from test_snapshot import auth


def fields(weight=10):
    values = rich_profiles.rich_fields(weight)
    for name, path, kind, options in [
        ("color", "attributes.value_ids", "keyword", {"attribute_key": "color"}),
        (
            "width",
            "attributes.numeric_scaled",
            "long",
            {"attribute_key": "width", "attribute_unit": "mm", "attribute_scale": 2},
        ),
        ("flag", "attributes.boolean_value", "boolean", {"attribute_key": "flag"}),
        ("description", "description", "text", {}),
        ("sku", "identifiers", "keyword", {}),
        ("views", "views", "long", {}),
        ("delivery", "offers.delivery_minutes", "long", {}),
        ("payment", "offers.payment_methods", "keyword", {}),
        ("area", "offers.service_area_ids", "keyword", {}),
    ]:
        values.append(
            field(
                name=name,
                path=path,
                type=kind,
                searchable=kind == "text" or name == "sku",
                weight=2 if kind == "text" or name == "sku" else None,
                filterable=kind != "text",
                facetable=kind != "text",
                sortable=kind != "text",
                **options,
            )
        )
    return values


def extended(f, monkeypatch):
    # rich() installs its own fields function. Patch that callable at the module
    # boundary while preserving the baseline function used for identifiers.
    base = rich_profiles.rich_fields

    def extended_fields(weight=10):
        monkeypatch.setattr(rich_profiles, "rich_fields", base)
        try:
            return fields(weight)
        finally:
            monkeypatch.setattr(rich_profiles, "rich_fields", extended_fields)

    monkeypatch.setattr(rich_profiles, "rich_fields", extended_fields)
    target, _ = rich_profiles.rich(f, monkeypatch)
    for item, width, flag, views in [("a", 1100, True, 20), ("b", 1400, False, 3)]:
        state = f["client"].get("/v1/canonical/entities/item/" + item, headers=auth(f)).json()
        accepted = {
            "entity": state["entity"],
            "result": {
                "head_revision": state["head_revision"],
                "domain_revision": state["domains"][0]["revision"],
            },
        }
        catalog = {
            **state["domains"][0]["payload"]["catalog"],
            "description": "specificdescription " + item,
            "identifiers": ["SKU-" + item],
            "attributes": [
                {
                    "key": "color",
                    "kind": "categorical",
                    "value_ids": ["red", "blue"] if item == "a" else ["red"],
                },
                {
                    "key": "width",
                    "kind": "numeric",
                    "numeric_scaled": width,
                    "numeric_scale": 2,
                    "unit": "mm",
                },
                {"key": "flag", "kind": "boolean", "boolean_value": flag},
            ],
            "ranking": {"feature_revision": "fixture-v1", "views": views},
        }
        value = mutation(
            "replace",
            accepted,
            event="attributes-" + item,
            payload={"title": "shared item", "catalog": catalog},
        )
        value["entity"] = {"type": "item", "id": item}
        response = post(f, value)
        assert response.status_code == 202, response.text
    for seller in ("red", "blue"):
        state = f["client"].get("/v1/catalog/offer/" + seller, headers=auth(f)).json()
        payload = {
            **state["payload"],
            "commercial_verified_until": "2099-01-01T00:00:00Z",
            "commercial_valid_from": "2020-01-01T00:00:00Z",
            "delivery_minutes": 30 if seller == "blue" else 10,
            "payment_methods": ["card", "pay_later"] if seller == "blue" else ["cash"],
            "delivery_methods": ["shipping"],
            "service_area_ids": ["area-0"],
            "discount_bps": 1000,
        }
        response = send(
            f,
            "offer",
            seller,
            operation="replace",
            incarnation=state["incarnation"],
            expected_head_revision=state["head_revision"],
            payload=payload,
        )
        assert response.status_code == 202, response.text
    drain_fanout(f, f["worker"])
    converge_item(f, UUID(target["generation_id"]))
    return target


def test_typed_attributes_units_existence_metrics_identifiers_and_full_same_offer(
    indexing, monkeypatch
):
    f = indexing
    extended(f, monkeypatch)
    query = {
        "q": "shared",
        "size": 4,
        "filters": [
            {"field": "width", "operator": "range", "value": {"gte": 1000, "lte": 1200}},
            {"field": "flag", "operator": "equals", "value": True},
        ],
        "facets": ["color", "width", "flag"],
        "sort": {"field": "views", "direction": "desc"},
    }
    response = profiles.search(f, query)
    assert response.status_code == 200, response.text
    value = response.json()
    assert [i["item_id"] for i in value["items"]] == ["a"]
    assert value["facets"]["color"] == [{"value": "blue", "count": 1}, {"value": "red", "count": 1}]
    assert value["facets"]["width"] == [{"value": "1100", "count": 1}]
    assert value["facets"]["flag"] == [{"value": "true", "count": 1}]
    assert profiles.search(f, {"q": "SKU-a", "size": 4}).json()["items"][0]["item_id"] == "a"
    assert profiles.search(f, {"q": "specificdescription", "size": 4}).json()["item_total"] == 2
    absent = profiles.search(
        f,
        {
            "q": "shared",
            "size": 4,
            "filters": [{"field": "color", "operator": "exists", "value": False}],
        },
    )
    assert absent.status_code == 200, absent.text
    assert [i["item_id"] for i in absent.json()["items"]] == ["shared"]
    offer = {
        "q": "shared",
        "size": 4,
        "currency": "USD",
        "amount_scale": 2,
        "filters": [
            {"field": "payment", "operator": "equals", "value": "pay_later"},
            {"field": "area", "operator": "in", "value": ["area-0"]},
            {"field": "delivery", "operator": "range", "value": {"lte": 40}},
            {"field": "stock", "operator": "equals", "value": "in_stock"},
        ],
        "facets": ["seller", "payment", "delivery"],
        "sort": {"field": "price", "direction": "desc"},
    }
    response = profiles.search(f, offer)
    assert response.status_code == 200, response.text
    assert response.json()["selected_offers"] == {"a": "blue"}
    assert response.json()["facets"]["payment"] == [
        {"value": "card", "count": 1},
        {"value": "pay_later", "count": 1},
    ]
    offer["filters"][2]["value"]["lte"] = 20
    assert profiles.search(f, offer).json()["item_total"] == 0


def test_extended_incremental_independent_rebuild_and_rollback(transitioning_profile, monkeypatch):
    from test_generation_rollback import finish_rollback, request_rollback
    from test_plan_generation_activation import take_activation

    from search_platform.indexing import plan_activation

    f = transitioning_profile
    previous = extended(f, monkeypatch)
    query = {
        "q": "shared",
        "size": 4,
        "filters": [{"field": "color", "operator": "in", "value": ["red", "blue"]}],
        "facets": ["color", "width", "flag"],
        "sort": {"field": "width", "direction": "desc"},
    }

    def result():
        response = profiles.search(f, query)
        assert response.status_code == 200, response.text
        return {key: response.json()[key] for key in ("items", "item_total", "facets")}

    before = result()
    target, activate = profiles.replacement_profile(f, previous, 10)
    activate()
    assert plan_activation.process(f["worker"], f["adapter"], take_activation(f)) == "active"
    assert result() == before
    response, identifier = request_rollback(f, previous["generation_id"])
    assert response.status_code == 202, response.text
    assert finish_rollback(f, identifier)["status"] == "rolled_back"
    assert result() == before


transitioning_profile = profiles.transitioning_profile


def test_generation_pins_group_and_categorical_attribute_recipe(transitioning_profile, monkeypatch):
    f = transitioning_profile
    original = profiles.registry_publication

    def configured(*args, **kwargs):
        value = original(*args, **kwargs)
        value["candidate"]["grouping"] = {
            "mode": "canonical_group_attributes",
            "attribute_keys": ["color"],
        }
        return value

    monkeypatch.setattr(profiles, "registry_publication", configured)
    previous = extended(f, monkeypatch)
    # a has multiple color values: qualified recipe falls back to its singleton.
    query = {
        "q": "shared",
        "size": 1,
        "grouping": "canonical_group",
        "facets": ["color"],
        "sort": {"field": "width", "direction": "desc"},
    }

    def traverse():
        cursor = None
        seen = []
        while True:
            response = profiles.search(f, {**query, **({"cursor": cursor} if cursor else {})})
            assert response.status_code == 200, response.text
            value = response.json()
            assert value["item_total"] == 3 and value["group_total"] == 3
            seen.extend(i["item_id"] for i in value["items"])
            cursor = value["next_cursor"]
            if cursor is None:
                return seen

    before = traverse()
    assert len(before) == len(set(before)) == 3
    from test_plan_generation_activation import take_activation

    from search_platform.indexing import plan_activation

    target, activate = profiles.replacement_profile(f, previous, 10)
    activate()
    assert plan_activation.process(f["worker"], f["adapter"], take_activation(f)) == "active"
    assert traverse() == before
    from test_generation_rollback import finish_rollback, request_rollback

    response, identifier = request_rollback(f, previous["generation_id"])
    assert response.status_code == 202, response.text
    assert finish_rollback(f, identifier)["status"] == "rolled_back"
    assert traverse() == before
