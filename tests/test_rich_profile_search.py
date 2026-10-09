"""Real rich query plans, same-offer counterexample and grouped cursors."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

import test_profile_search as profile_tests
from test_acceptance import post
from test_acceptance import setup as setup
from test_capability_parity import converge_item
from test_indexing import indexing as indexing
from test_lexical_registry import field
from test_mutation_lifecycle import mutation
from test_projection import projection as projection
from test_rich_catalog import drain_fanout, ref, send, visible


def rich_fields(weight=10):
    values = profile_tests.profile_fields_original(weight)
    for name, path, kind in [
        ("brand", "brand_id", "keyword"),
        ("group", "group_id", "keyword"),
        ("price", "offers.price_amount", "long"),
        ("stock", "offers.stock_state", "keyword"),
        ("seller", "offers.seller_id", "keyword"),
        ("eligible", "offers.eligible", "boolean"),
        ("source", "source_id", "keyword"),
        ("source_priority", "source_priority", "long"),
    ]:
        values.append(
            field(
                name=name,
                path=path,
                type=kind,
                searchable=False,
                weight=None,
                filterable=True,
                facetable=True,
                sortable=True,
            )
        )
    return values


def rich(f, monkeypatch, *, valid_until=None):
    monkeypatch.setattr(
        profile_tests, "profile_fields_original", profile_tests.profile_fields, raising=False
    )
    monkeypatch.setattr(profile_tests, "profile_fields", rich_fields)
    target = profile_tests.populated(f)
    group = visible(f, "group", "group", send(f, "group", "group").json())
    brand = visible(f, "brand", "brand", send(f).json())
    for item in ("a", "b"):
        state = (
            f["client"]
            .get(
                f"/v1/canonical/entities/item/{item}",
                headers={"Authorization": "Bearer " + f["tokens"][0]},
            )
            .json()
        )
        accepted = {
            "entity": state["entity"],
            "result": {
                "head_revision": state["head_revision"],
                "domain_revision": state["domains"][0]["revision"],
            },
        }
        value = mutation(
            "replace",
            accepted,
            event="catalog-" + item,
            payload={"title": "shared item", "catalog": {"group": ref(group), "brand": ref(brand)}},
        )
        value["entity"] = {"type": "item", "id": item}
        r = post(f, value)
        assert r.status_code == 202, r.text
    state = (
        f["client"]
        .get("/v1/canonical/entities/item/a", headers={"Authorization": "Bearer " + f["tokens"][0]})
        .json()
    )
    until = valid_until or (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    for seller, stock, amount in (("red", "out_of_stock", 1000), ("blue", "in_stock", 1200)):
        inv = send(
            f,
            "inventory",
            seller,
            payload={
                "type": "inventory",
                "seller_id": seller,
                "stock_state": stock,
                "quantity": "0" if seller == "red" else "5",
                "unit": "each",
                "verified_until": until,
            },
        )
        assert inv.status_code == 202, inv.text
        inventory = visible(f, "inventory", seller, inv.json())
        offer = send(
            f,
            "offer",
            seller,
            payload={
                "type": "offer",
                "item": {"id": "a", "incarnation": state["entity"]["incarnation"]},
                "inventory": ref(inventory),
                "seller_id": seller,
                "market": "US",
                "price_amount": amount,
                "currency": "USD",
                "amount_scale": 2,
                "valid_until": until,
            },
        )
        assert offer.status_code == 202, offer.text
        visible(f, "offer", seller, offer.json())
    drain_fanout(f, f["worker"])
    converge_item(f, UUID(target["generation_id"]))
    return target, brand


def test_correlated_numeric_filters_sort_facets_and_invalid_types(indexing, monkeypatch):
    f = indexing
    rich(f, monkeypatch)
    query = {
        "q": "shared",
        "currency": "USD",
        "amount_scale": 2,
        "filters": [
            {"field": "price", "operator": "range", "value": {"lte": 1100}},
            {"field": "stock", "operator": "equals", "value": "in_stock"},
        ],
        "sort": {"field": "price", "direction": "asc"},
        "facets": ["seller", "price", "brand"],
    }
    response = profile_tests.search(f, query)
    assert response.status_code == 200, response.text
    assert response.json()["item_total"] == 0
    query["filters"][0]["value"]["lte"] = 1300
    response = profile_tests.search(f, query)
    assert response.status_code == 200, response.text
    result = response.json()
    assert [i["item_id"] for i in result["items"]] == ["a"]
    assert result["selected_offers"] == {"a": "blue"}
    assert result["facets"]["seller"] == [{"value": "blue", "count": 1}]
    assert result["facets"]["price"] == [{"value": "1200", "count": 1}]
    query["filters"][0] = {"field": "price", "operator": "equals", "value": "1200"}
    assert profile_tests.search(f, query).status_code == 400


def test_offer_and_independent_inventory_race_preserves_both_current_domains(indexing, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    f = indexing
    target, _ = rich(f, monkeypatch)
    headers = {"Authorization": "Bearer " + f["tokens"][0]}
    states = {
        kind: f["client"].get(f"/v1/catalog/{kind}/blue", headers=headers).json()
        for kind in ("offer", "inventory")
    }

    def replace(kind):
        state = states[kind]
        payload = {
            **state["payload"],
            **({"price_amount": 1300} if kind == "offer" else {"quantity": "7"}),
        }
        return send(
            f,
            kind,
            "blue",
            operation="replace",
            incarnation=state["incarnation"],
            expected_head_revision=state["head_revision"],
            payload=payload,
        )

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(replace, ("offer", "inventory")))
    assert [response.status_code for response in responses] == [202, 202]
    drain_fanout(f, f["worker"])
    converge_item(f, UUID(target["generation_id"]))
    result = profile_tests.search(
        f,
        {
            "q": "shared",
            "size": 4,
            "currency": "USD",
            "amount_scale": 2,
            "filters": [{"field": "stock", "operator": "equals", "value": "in_stock"}],
            "sort": {"field": "price", "direction": "asc"},
            "facets": ["price"],
        },
    )
    assert result.status_code == 200, result.text
    assert result.json()["selected_offers"] == {"a": "blue"}
    assert result.json()["facets"]["price"] == [{"value": "1300", "count": 1}]
    assert (
        f["client"].get("/v1/catalog/inventory/blue", headers=headers).json()["payload"]["quantity"]
        == "7"
    )


def test_grouped_cursor_counts_items_facets_and_unique_groups(indexing, monkeypatch):
    f = indexing
    target, brand = rich(f, monkeypatch)
    query = {
        "q": "shared",
        "size": 1,
        "grouping": "canonical_group",
        "facets": ["brand"],
        "sort": {"field": "identifier", "direction": "asc"},
    }
    response = profile_tests.search(f, query)
    assert response.status_code == 200, response.text
    first = response.json()
    assert first["item_total"] == 3 and first["group_total"] == 2
    assert first["facets"]["brand"] == [{"value": "brand", "count": 2}]
    second = profile_tests.search(f, {**query, "cursor": first["next_cursor"]})
    assert second.status_code == 200, second.text
    assert [i["item_id"] for i in first["items"] + second.json()["items"]] == ["a", "shared"]
    changed = send(
        f,
        operation="replace",
        incarnation=brand["incarnation"],
        expected_head_revision=2,
        payload={"type": "brand", "name": "Changed"},
    )
    assert changed.status_code == 202, changed.text
    assert profile_tests.search(f, {**query, "cursor": first["next_cursor"]}).status_code == 409


def traversal(f, query):
    pages = []
    cursor = None
    for _ in range(10):
        response = profile_tests.search(f, {**query, **({"cursor": cursor} if cursor else {})})
        assert response.status_code == 200, response.text
        value = response.json()
        pages.extend(value["items"])
        cursor = value["next_cursor"]
        if cursor is None:
            assert len({i["item_id"] for i in pages}) == len(pages)
            return pages
    raise AssertionError("cursor traversal did not terminate")


def test_rich_incremental_independent_rebuild_and_retained_rollback(
    transitioning_profile, monkeypatch
):
    from test_generation_rollback import finish_rollback, request_rollback
    from test_plan_generation_activation import take_activation

    from search_platform.indexing import plan_activation

    f = transitioning_profile
    previous, _ = rich(f, monkeypatch)
    queries = [
        {"q": "shared", "facets": ["brand", "group"], "size": 4},
        {"q": "shared", "grouping": "canonical_group", "facets": ["brand"], "size": 4},
        *[
            {
                "q": "shared",
                "currency": "USD",
                "amount_scale": 2,
                "filters": [
                    {"field": "price", "operator": "range", "value": {"gte": 1100, "lte": 1300}},
                    {"field": "stock", "operator": "in", "value": ["in_stock"]},
                    {"field": "eligible", "operator": "equals", "value": True},
                ],
                "facets": ["price", "seller", "stock", "eligible"],
                "sort": {"field": "price", "direction": direction},
                "size": 4,
            }
            for direction in ("asc", "desc")
        ],
        {
            "q": "shared",
            "filters": [{"field": "brand", "operator": "exists", "value": False}],
            "size": 4,
        },
    ]

    def public_results():
        result = []
        for query in queries:
            response = profile_tests.search(f, query)
            assert response.status_code == 200, response.text
            value = response.json()
            result.append(
                {
                    key: value[key]
                    for key in ("items", "item_total", "group_total", "facets", "selected_offers")
                }
            )
        return result

    cursor_query = {
        "q": "shared",
        "size": 1,
        "grouping": "canonical_group",
        "sort": {"field": "identifier", "direction": "desc"},
    }
    before = public_results()
    before_pages = traversal(f, cursor_query)
    cursor = profile_tests.search(f, cursor_query).json()["next_cursor"]
    target, activate = profile_tests.replacement_profile(f, previous, 10)
    assert public_results() == before
    activate()
    assert plan_activation.process(f["worker"], f["adapter"], take_activation(f)) == "active"
    assert target["generation_id"] != previous["generation_id"]
    assert public_results() == before
    assert traversal(f, cursor_query) == before_pages
    assert profile_tests.search(f, {**cursor_query, "cursor": cursor}).status_code == 409
    response, identifier = request_rollback(f, previous["generation_id"])
    assert response.status_code == 202, response.text
    assert finish_rollback(f, identifier)["status"] == "rolled_back"
    assert public_results() == before
    assert traversal(f, cursor_query) == before_pages


transitioning_profile = profile_tests.transitioning_profile


def test_multiple_sources_have_durable_priority_and_correlated_offer_counts(indexing, monkeypatch):
    from sqlalchemy import text
    from test_acceptance import body
    from test_publication import publication_body

    from search_platform.infrastructure.local_provision import provision

    f = indexing
    with f["admin"].begin() as c:
        c.execute(
            text(
                "INSERT INTO platform.catalog_ordering VALUES(:t,'source','item','platform_cas',1)"
            ),
            {"t": f["tenants"][0]},
        )
    target, _ = rich(f, monkeypatch)
    provision(f["admin"], f["tenants"][0], "other")
    with f["admin"].begin() as c:
        c.execute(
            text(
                "INSERT INTO platform.catalog_ordering VALUES(:t,'other','item','platform_cas',5)"
            ),
            {"t": f["tenants"][0]},
        )
    created = post(
        f,
        body(
            event_id="other-item",
            source_id="other",
            entity={"type": "item", "id": "other-item"},
            payload={"title": "shared item"},
        ),
        token=f["other"],
    )
    assert created.status_code == 202, created.text
    owned_scope = (
        f["client"]
        .get("/v1/canonical/owned-item-scope", headers={"Authorization": "Bearer " + f["other"]})
        .json()["scope_id"]
    )
    publication_request = publication_body(["other-item"], publication_id="other-publication")
    publication_request["scope"]["scope_id"] = owned_scope
    published = f["client"].post(
        "/v1/publications",
        json=publication_request,
        headers={"Authorization": "Bearer " + f["other"]},
    )
    assert published.status_code == 202, published.text
    converge_item(f, UUID(target["generation_id"]))
    response = profile_tests.search(
        f,
        {
            "q": "shared",
            "size": 4,
            "facets": ["source"],
            "sort": {"field": "source_priority", "direction": "asc"},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["items"][-1]["item_id"] == "other-item"
    assert response.json()["facets"]["source"] == [
        {"value": "source", "count": 3},
        {"value": "other", "count": 1},
    ]
    other_response = f["client"].post(
        "/v1/search",
        json={
            "q": "shared",
            "size": 4,
            "currency": "USD",
            "amount_scale": 2,
            "facets": ["seller"],
            "filters": [{"field": "stock", "operator": "equals", "value": "in_stock"}],
        },
        headers={"Authorization": "Bearer " + f["other"]},
    )
    assert other_response.status_code == 200, other_response.text
    assert other_response.json()["item_total"] == 1
    assert other_response.json()["facets"]["seller"] == [{"value": "blue", "count": 1}]


def test_engine_cannot_forge_rich_facets_or_remove_dependency_evidence(indexing, monkeypatch):
    import copy

    import httpx

    f = indexing
    rich(f, monkeypatch)
    original = f["client"].app.state.search_engine.request

    def forged(method, path, **kwargs):
        response = original(method, path, **kwargs)
        if method == "POST" and path == "/_search" and response.status_code == 200:
            value = copy.deepcopy(response.json())
            for hit in value["hits"]["hits"]:
                hit["_source"]["brand_id"] = "forged"
                hit["_source"]["catalog_dependencies"] = []
            return httpx.Response(200, json=value)
        return response

    monkeypatch.setattr(f["client"].app.state.search_engine, "request", forged)
    response = profile_tests.search(f, {"q": "shared", "size": 4, "facets": ["brand"]})
    assert response.status_code == 200, response.text
    assert response.json()["items"] == [] and response.json()["facets"]["brand"] == []
