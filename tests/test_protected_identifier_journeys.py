"""Canonical catalog, exact intent and durable public cursors over real dependencies."""

import os
from uuid import UUID

import pytest
from sqlalchemy import text
from test_acceptance import post
from test_acceptance import setup as setup
from test_capability_parity import converge_item
from test_extended_rich_profile import extended
from test_indexing import indexing as indexing
from test_mutation_lifecycle import mutation
from test_projection import projection as projection
from test_rich_catalog import drain_fanout, ref, send, visible
from test_snapshot import auth

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)
RAW_ALIAS = "  MODEL-A15/Cafe\u0301-۰۰۱  "


def _call(f, path, body):
    return f["client"].post(path, json=body, headers=auth(f))


def _v1(f, body):
    return _call(f, "/v1/search", body)


def _successful(response):
    assert response.status_code == 200, response.text
    return response.json()


def _items(response):
    return [item["item_id"] for item in _successful(response)["items"]]


@pytest.fixture
def protected_catalog(indexing, monkeypatch):
    f = indexing
    target = extended(f, monkeypatch)
    for item in ("a", "b"):
        response = f["client"].get("/v1/canonical/entities/item/" + item, headers=auth(f))
        assert response.status_code == 200, response.text
        state = response.json()
        domain = next(d for d in state["domains"] if d["domain"] == "metadata")
        accepted = {
            "entity": state["entity"],
            "result": {
                "head_revision": state["head_revision"],
                "domain_revision": domain["revision"],
            },
        }
        catalog = {**domain["payload"]["catalog"]}
        catalog["identifiers"] = [*catalog["identifiers"], "MODEL-A15", RAW_ALIAS]
        value = mutation(
            "replace",
            accepted,
            event="protected-alias-" + item,
            payload={"title": domain["payload"]["title"], "catalog": catalog},
        )
        value["entity"] = {"type": "item", "id": item}
        response = post(f, value)
        assert response.status_code == 202, response.text
    drain_fanout(f, f["worker"])
    converge_item(f, UUID(target["generation_id"]))
    return f


@pytest.mark.parametrize(
    "mode,prefix", [("legacy", "v1."), ("scalable", "v2."), ("indexed", "v3.")]
)
def test_v1_exact_intent_filters_and_cursor_binding(protected_catalog, monkeypatch, mode, prefix):
    f = protected_catalog
    settings = f["client"].app.state.settings
    monkeypatch.setattr(settings, "search_indexed_enabled", mode == "indexed")
    monkeypatch.setattr(settings, "search_scalable_enabled", mode == "scalable")
    selected = [{"field": "sku", "value": "MODEL-A15"}]
    base = {
        "q": "unrelated words",
        "protected_identifiers": selected,
        "size": 4,
        "sort": {"field": "identifier", "direction": "asc"},
    }
    broad = _v1(f, base)
    assert _items(broad) == ["a", "b"]
    assert broad.json()["item_total"] == 2
    assert _items(
        _v1(
            f,
            {**base, "q": "shared", "protected_identifiers": [{"field": "sku", "value": "SKU-a"}]},
        )
    ) == ["a"]
    missing = _v1(
        f,
        {
            **base,
            "q": "shared",
            "protected_identifiers": [{"field": "sku", "value": "SKU-missing"}],
        },
    )
    assert _items(missing) == []
    assert missing.json()["item_total"] == 0
    contradictory = _v1(
        f,
        {
            **base,
            "q": "shared",
            "protected_identifiers": [
                {"field": "sku", "value": "SKU-a"},
                {"field": "identifier", "value": "b"},
            ],
        },
    )
    assert _items(contradictory) == []
    for width, expected in ((1100, ["a"]), (1400, ["b"])):
        response = _v1(
            f, {**base, "filters": [{"field": "width", "operator": "equals", "value": width}]}
        )
        assert _items(response) == expected

    offer = {
        **base,
        "currency": "USD",
        "amount_scale": 2,
        "filters": [
            {"field": "price", "operator": "range", "value": {"lte": 1100}},
            {"field": "stock", "operator": "equals", "value": "in_stock"},
        ],
    }
    assert _items(_v1(f, offer)) == []
    offer["filters"][0]["value"]["lte"] = 1300
    matching_offer = _v1(f, offer)
    assert _items(matching_offer) == ["a"]
    assert matching_offer.json()["selected_offers"] == {"a": "blue"}

    paginated = {**base, "size": 1, "facets": ["identifier"]}
    first = _v1(f, paginated)
    assert _items(first) == ["a"]
    cursor = first.json()["next_cursor"]
    assert cursor.startswith(prefix)
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    calls = []

    def observed(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    with monkeypatch.context() as guarded:
        guarded.setattr(adapter, "request", observed)
        for policy in ([], [{"field": "sku", "value": "SKU-a"}]):
            rejected = _v1(f, {**paginated, "cursor": cursor, "protected_identifiers": policy})
            assert rejected.status_code == 400, rejected.text
            assert rejected.json()["error"]["code"] == "SEARCH_CURSOR_MISMATCH"
        unknown = _v1(f, {**base, "protected_identifiers": [{"field": "model", "value": "A15"}]})
        assert unknown.status_code == 400, unknown.text
        assert unknown.json()["error"]["code"] == "INVALID_PROTECTED_IDENTIFIER"
        assert calls == []

    second = _v1(f, {**paginated, "cursor": cursor})
    assert _items(second) == ["b"]
    assert second.json()["next_cursor"] is None
    assert second.json()["item_total"] == 2
    assert second.json()["facets"] == first.json()["facets"]
    assert _v1(f, {**paginated, "cursor": cursor}).content == second.content
    released = _call(f, "/v1/search/cursors/release", {"cursor": cursor})
    assert released.status_code == 204, released.text
    assert _v1(f, {**paginated, "cursor": cursor}).status_code == 400


def test_v2_inherits_raw_exact_intent_from_durable_context(protected_catalog, monkeypatch):
    f = protected_catalog
    with f["admin"].connect() as connection:
        generation = (
            connection.execute(
                text(
                    "SELECT * FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
                ),
                {"tenant": f["tenants"][0]},
            )
            .mappings()
            .one()
        )
    for item, brand_id in (("a", "brand-a"), ("b", "brand-b"), ("shared", "brand-unprotected")):
        created_brand = send(f, "brand", brand_id)
        assert created_brand.status_code == 202, created_brand.text
        brand = visible(f, "brand", brand_id, created_brand.json())
        state_response = f["client"].get("/v1/canonical/entities/item/" + item, headers=auth(f))
        assert state_response.status_code == 200, state_response.text
        state = state_response.json()
        domain = next(d for d in state["domains"] if d["domain"] == "metadata")
        accepted = {
            "entity": state["entity"],
            "result": {
                "head_revision": state["head_revision"],
                "domain_revision": domain["revision"],
            },
        }
        catalog = {**(domain["payload"].get("catalog") or {}), "brand": ref(brand)}
        value = mutation(
            "replace",
            accepted,
            event="protected-facet-brand-" + item,
            payload={"title": domain["payload"]["title"], "catalog": catalog},
        )
        value["entity"] = {"type": "item", "id": item}
        response = post(f, value)
        assert response.status_code == 202, response.text
    drain_fanout(f, f["worker"])
    converge_item(f, generation["generation_id"])
    candidate = {
        "schema_version": "1.0",
        "compilation_id": generation["compilation_id"],
        "compiled_semantic_digest": generation["compiled_semantic_digest"],
        "revision": 1,
        "global_facets": [
            {
                "id": "brand",
                "field": "brand",
                "priority": 1,
                "domain": {"kind": "open_keyword"},
                "initial_limit": 1,
                "browse_size": 1,
            }
        ],
        "default_global_facets": ["brand"],
    }
    published = _call(
        f,
        "/v1/contextual-facet-policies/revisions",
        {
            "publication_id": "protected-policy",
            "expected_head_revision": None,
            "candidate": candidate,
        },
    )
    assert published.status_code == 201, published.text
    monkeypatch.setattr(f["client"].app.state.settings, "search_indexed_enabled", True)
    policy = [{"field": "sku", "value": RAW_ALIAS}]
    first = _call(
        f,
        "/v2/search",
        {
            "q": "unrelated words",
            "protected_identifiers": policy,
            "size": 1,
            "sort": {"field": "identifier", "direction": "asc"},
            "explore_facets": True,
        },
    )
    assert _items(first) == ["a"]
    assert first.json()["item_total"] == 2
    assert first.json()["facets"][0]["buckets"] == [{"value": "brand-a", "count": 1}]
    facet_cursor = first.json()["facets"][0]["more_cursor"]
    assert facet_cursor.startswith("v4.facet.")
    cursor = first.json()["next_cursor"]
    assert cursor.startswith("v4.hits.")
    context = first.json()["context"]["token"]
    with f["admin"].connect() as connection:
        saved = connection.execute(
            text(
                "SELECT contextual_request FROM platform.indexed_search_session WHERE tenant_id=:tenant AND search_contract='contextual-facets-v1'"
            ),
            {"tenant": f["tenants"][0]},
        ).scalar_one()
    assert saved["protected_identifiers"] == policy
    assert saved["protected_identifiers"][0]["value"].encode() == RAW_ALIAS.encode()

    adapter = f["client"].app.state.search_engine
    original = adapter.request
    calls = []

    def observed(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    with monkeypatch.context() as guarded:
        guarded.setattr(adapter, "request", observed)
        for override in ([], policy, [{"field": "sku", "value": "SKU-a"}]):
            rejected = _call(f, "/v2/search", {"cursor": cursor, "protected_identifiers": override})
            assert rejected.status_code == 400, rejected.text
        assert calls == []

    second = _call(f, "/v2/search", {"cursor": cursor})
    assert _items(second) == ["b"]
    assert second.json()["item_total"] == 2
    assert second.json()["next_cursor"] is None
    assert second.json()["facets"] == first.json()["facets"]
    assert _call(f, "/v2/search", {"cursor": cursor}).content == second.content

    more = _call(f, "/v2/search/facets/more", {"cursor": facet_cursor})
    more_facet = _successful(more)["facet"]
    assert more_facet["id"] == "brand"
    assert more_facet["buckets"] == [{"value": "brand-b", "count": 1}]
    assert _call(f, "/v2/search/facets/more", {"cursor": facet_cursor}).content == more.content
    if more_facet["more_cursor"] is not None:
        exhausted = _call(f, "/v2/search/facets/more", {"cursor": more_facet["more_cursor"]})
        terminal_facet = _successful(exhausted)["facet"]
        assert terminal_facet["buckets"] == []
        assert terminal_facet["complete"] is True
        assert terminal_facet["more_cursor"] is None

    released = _call(f, "/v2/search/contexts/release", {"context": context})
    assert released.status_code == 204, released.text
    assert _call(f, "/v2/search", {"cursor": cursor}).status_code == 400
    assert _call(f, "/v2/search/facets/more", {"cursor": facet_cursor}).status_code == 400
    with f["admin"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:tenant"
                ),
                {"tenant": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
