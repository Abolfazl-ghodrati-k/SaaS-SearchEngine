"""Real visible-scope spelling alternatives, unchanged search work and paid replay."""

import os
from contextlib import contextmanager
from copy import deepcopy

import httpx
import pytest
import test_profile_search as profile_tests
from sqlalchemy import event, text
from test_acceptance import setup as setup
from test_capability_parity import converge_item
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as _contextual_fixture
from test_customer_accounts import customer_env as customer_env
from test_indexing import indexing as indexing
from test_lexical_registry import field
from test_projection import projection as projection
from test_protected_customer_billing import (
    TOPUP,
    _financial_state,
    _items,
    _paid,
    _quote,
    _release,
    _replay,
)
from test_protected_customer_billing import protected_customer as protected_customer
from test_rich_catalog import drain_fanout, send
from test_snapshot import auth

from search_platform.indexing.document import identity

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)
AGGREGATION = "query_correction"


@pytest.fixture
def correction_catalog(indexing, monkeypatch):
    """Reuse the managed fixture, with a direct-category field for scope tests."""
    original = profile_tests.profile_fields

    def fields(weight=10):
        return original(weight) + [
            field(
                name="category",
                path="category_direct_ids",
                type="keyword",
                searchable=False,
                weight=None,
                filterable=True,
                facetable=True,
            )
        ]

    monkeypatch.setattr(profile_tests, "profile_fields", fields)
    with contextmanager(_contextual_fixture.__wrapped__)(indexing, monkeypatch) as f:
        # Direct categories select catalog-index-v2, whose offer scope requires
        # explicit commercial freshness beyond the older rich fixture's fields.
        for seller in ("red", "blue"):
            current = f["client"].get("/v1/catalog/offer/" + seller, headers=auth(f))
            assert current.status_code == 200, current.text
            state = current.json()
            response = send(
                f,
                "offer",
                seller,
                operation="replace",
                incarnation=state["incarnation"],
                expected_head_revision=state["head_revision"],
                payload={
                    **state["payload"],
                    "commercial_verified_until": "2099-01-01T00:00:00Z",
                    "commercial_valid_from": "2020-01-01T00:00:00Z",
                },
            )
            assert response.status_code == 202, response.text
        drain_fanout(f, f["worker"])
        converge_item(f, _generation(f)["generation_id"])
        yield f


def _value(response):
    assert response.status_code == 200, response.text
    return response.json()


def _correction(response, reason, suggestions=None):
    value = _value(response)
    expected = suggestions or []
    assert value["query_correction"] == {
        "status": "suggested" if expected else "abstained",
        "reason": reason,
        "automatic": False,
        "suggestions": expected,
    }
    return value


def _shared():
    return [{"q": "shared", "original": "sharxd", "replacement": "shared"}]


def _generation(f):
    with f["admin"].connect() as connection:
        return (
            connection.execute(
                text(
                    "SELECT * FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                ),
                {"t": f["tenants"][0]},
            )
            .mappings()
            .one()
        )


def test_correction_preserves_empty_results_facets_and_single_search_budget(
    correction_catalog, monkeypatch
):
    f = correction_catalog
    payload = {"q": "sharxd", "size": 4}
    baseline = _value(call(f, "/v2/search", payload))
    assert baseline["items"] == [] and baseline["item_total"] == 0
    assert "query_correction" not in baseline
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    searches, statements = [], []
    engine = f["client"].app.state.engine

    def observed(method, path, **kwargs):
        if path == "/_search":
            assert engine.pool.checkedout() == 0
            searches.append(kwargs["json"])
        return original(method, path, **kwargs)

    def sql(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    monkeypatch.setattr(adapter, "request", observed)
    event.listen(engine, "before_cursor_execute", sql)
    try:
        response = call(f, "/v2/search", {**payload, "suggest_corrections": True})
    finally:
        event.remove(engine, "before_cursor_execute", sql)
    value = _correction(response, "unique_single_edit", _shared())
    assert len(searches) == 1 and len(statements) == 7
    assert value["items"] == baseline["items"] and value["item_total"] == 0
    assert value["facets"] == baseline["facets"]
    assert value["selected_offers"] == {} and value["next_cursor"] is None
    assert value["total_relation"] == "exact"
    assert value["total_scope"] == "indexed_pit_matches"
    assert searches[0]["pit"]["id"]
    candidate = searches[0]["aggs"][AGGREGATION]
    assert candidate["global"] == {} and set(candidate["aggs"]) == {"t0"}
    assert candidate["aggs"]["t0"]["aggs"]["candidates"]["top_hits"]["size"] == 16
    corrected = _value(call(f, "/v2/search", {**payload, "q": "shared"}))
    assert corrected["item_total"] == 3
    assert {item["item_id"] for item in corrected["items"]} == {"a", "b", "shared"}
    assert "query_correction" not in corrected


def test_first_page_only_and_cursor_override_remains_closed(correction_catalog, monkeypatch):
    f = correction_catalog
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    searches = []

    def observed(method, path, **kwargs):
        if path == "/_search":
            searches.append(kwargs["json"])
        return original(method, path, **kwargs)

    monkeypatch.setattr(adapter, "request", observed)
    first = _correction(
        call(
            f,
            "/v2/search",
            {"q": "shared", "size": 1, "explore_facets": True, "suggest_corrections": True},
        ),
        "results_present",
    )
    assert first["next_cursor"] and first["facets"][0]["more_cursor"]
    for route, cursor in (
        ("/v2/search", first["next_cursor"]),
        ("/v2/search/facets/more", first["facets"][0]["more_cursor"]),
    ):
        searches.clear()
        continuation = call(f, route, {"cursor": cursor})
        value = _value(continuation)
        assert "query_correction" not in value
        assert len(searches) == 1
        assert AGGREGATION not in searches[0].get("aggs", {})
        assert call(f, route, {"cursor": cursor}).content == continuation.content
        rejected = call(f, route, {"cursor": cursor, "suggest_corrections": True})
        assert rejected.status_code == 400, rejected.text
    released = call(f, "/v2/search/contexts/release", {"context": first["context"]["token"]})
    assert released.status_code == 204, released.text


@pytest.mark.parametrize(
    "payload,reason",
    [
        ({"q": "A15"}, "unsupported_query"),
        ({"q": "byte"}, "unsupported_query"),
        ({"q": "inches"}, "unsupported_query"),
        ({"q": "sаmsung"}, "unsupported_query"),  # Cyrillic a amid Latin letters.
        ({"q": "sharxd,"}, "unsupported_query"),
        ({"q": "x" * 33}, "unsupported_query"),
        ({"q": "one two six ten one two six ten one"}, "unsupported_query"),
        ({"q": "sharxd", "grouping": "canonical_group"}, "unsupported_query"),
        (
            {"q": "sharxd", "protected_identifiers": [{"field": "identifier", "value": "missing"}]},
            "protected_query",
        ),
    ],
)
def test_unsafe_or_unsupported_queries_do_not_collect_candidates(
    correction_catalog, monkeypatch, payload, reason
):
    f = correction_catalog
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    searches = []

    def observed(method, path, **kwargs):
        if path == "/_search":
            searches.append(kwargs["json"])
        return original(method, path, **kwargs)

    monkeypatch.setattr(adapter, "request", observed)
    _correction(call(f, "/v2/search", {**payload, "suggest_corrections": True}), reason)
    assert searches
    assert all(AGGREGATION not in query.get("aggs", {}) for query in searches)


@pytest.mark.parametrize(
    "extra,expected",
    [
        ({"filters": [{"field": "identifier", "operator": "equals", "value": "missing"}]}, False),
        ({"filters": [{"field": "brand", "operator": "equals", "value": "missing"}]}, False),
        ({"filters": [{"field": "source", "operator": "equals", "value": "missing"}]}, False),
        (
            {
                "currency": "USD",
                "amount_scale": 2,
                "filters": [
                    {"field": "price", "operator": "range", "value": {"lte": 1100}},
                    {"field": "stock", "operator": "equals", "value": "in_stock"},
                ],
            },
            False,
        ),
        (
            {
                "currency": "USD",
                "amount_scale": 2,
                "filters": [
                    {"field": "price", "operator": "range", "value": {"lte": 1300}},
                    {"field": "stock", "operator": "equals", "value": "in_stock"},
                ],
            },
            True,
        ),
    ],
)
def test_candidates_preserve_root_source_and_correlated_offer_filters(
    correction_catalog, extra, expected
):
    ordinary = _value(call(correction_catalog, "/v2/search", {"q": "shared", "size": 4, **extra}))
    assert ordinary["item_total"] == (1 if expected else 0), ordinary
    if expected:
        assert ordinary["items"] == [{"item_id": "a", "title": "shared item"}]
        assert ordinary["selected_offers"] == {"a": "blue"}
    response = call(
        correction_catalog, "/v2/search", {"q": "sharxd", "suggest_corrections": True, **extra}
    )
    value = _correction(
        response,
        "unique_single_edit" if expected else "no_candidate",
        _shared() if expected else [],
    )
    assert value["items"] == [] and value["item_total"] == 0
    assert value["facets"][0]["buckets"] == []


def test_category_scope_and_suppression_cannot_supply_alternatives(correction_catalog):
    f = correction_catalog
    candidate = deepcopy(f["contextual_candidate"])
    candidate.update(
        revision=2,
        category_field="category",
        taxonomy={
            "id": "correction-shop",
            "revision": "1",
            "nodes": [
                {"id": "phones", "parent": None, "priority": 1},
                {"id": "other", "parent": None, "priority": 2},
            ],
        },
        scopes=[
            {
                "id": scope,
                "root_category_id": scope,
                "include_descendants": False,
                "profile_id": None,
                "attribute_filter_fields": [],
                "facets": [],
                "default_facets": [],
            }
            for scope in ("phones", "other")
        ],
    )
    published = call(
        f,
        "/v1/contextual-facet-policies/revisions",
        {
            "publication_id": "correction-scopes",
            "expected_head_revision": 1,
            "candidate": candidate,
        },
    )
    assert published.status_code == 201, published.text
    adapter = f["client"].app.state.search_engine
    generation = _generation(f)
    for item in ("a", "b"):
        response = adapter.request(
            "POST",
            f"/{generation['physical_index']}/_update/{identity(f['tenants'][0], item)}",
            json={"doc": {"category_direct_ids": ["phones"]}},
        )
        assert response.status_code == 200, response.text
    adapter.request("POST", f"/{generation['physical_index']}/_refresh").raise_for_status()
    payload = {"q": "sharxd", "suggest_corrections": True}
    _correction(
        call(f, "/v2/search", {**payload, "category_scopes": ["phones"]}),
        "unique_single_edit",
        _shared(),
    )
    _correction(call(f, "/v2/search", {**payload, "category_scopes": ["other"]}), "no_candidate")
    try:
        with f["admin"].begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO platform.indexed_search_security(tenant_id,suppressed_items) VALUES(:t,ARRAY['a','b']) ON CONFLICT(tenant_id) DO UPDATE SET suppressed_items=excluded.suppressed_items"
                ),
                {"t": f["tenants"][0]},
            )
        _correction(call(f, "/v2/search", payload), "no_candidate")
    finally:
        with f["admin"].begin() as connection:
            connection.execute(
                text("DELETE FROM platform.indexed_search_security WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            )


def test_suppression_change_before_completion_rejects_collected_words(
    correction_catalog, monkeypatch
):
    f = correction_catalog
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    changed = False

    def suppress(method, path, **kwargs):
        nonlocal changed
        response = original(method, path, **kwargs)
        if path == "/_search" and not changed:
            with f["admin"].begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO platform.indexed_search_security(tenant_id,suppressed_items) VALUES(:t,ARRAY['a','b'])"
                    ),
                    {"t": f["tenants"][0]},
                )
            changed = True
        return response

    monkeypatch.setattr(adapter, "request", suppress)
    try:
        response = call(f, "/v2/search", {"q": "sharxd", "suggest_corrections": True})
        assert changed and response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "SEARCH_CURSOR_STALE"
        assert "shared" not in response.text
    finally:
        with f["admin"].begin() as connection:
            connection.execute(
                text("DELETE FROM platform.indexed_search_security WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            )


def test_persian_word_uses_the_existing_analyzer_and_visible_titles(correction_catalog):
    f = correction_catalog
    adapter = f["client"].app.state.search_engine
    generation = _generation(f)
    for item in ("a", "b"):
        response = adapter.request(
            "POST",
            f"/{generation['physical_index']}/_update/{identity(f['tenants'][0], item)}",
            json={"doc": {"title": "سامسونگ"}},
        )
        assert response.status_code == 200, response.text
    adapter.request("POST", f"/{generation['physical_index']}/_refresh").raise_for_status()
    value = _correction(
        call(f, "/v2/search", {"q": "سامسونک", "suggest_corrections": True}),
        "unique_single_edit",
        [{"q": "سامسونگ", "original": "سامسونک", "replacement": "سامسونگ"}],
    )
    assert value["items"] == [] and value["item_total"] == 0


def test_one_word_changes_and_two_misspellings_do_not_combine(correction_catalog, monkeypatch):
    f = correction_catalog
    payload = {"q": "sharxd item", "size": 4}
    baseline = _value(call(f, "/v2/search", payload))
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    searches = []

    def observed(method, path, **kwargs):
        if path == "/_search":
            searches.append(kwargs["json"])
        return original(method, path, **kwargs)

    monkeypatch.setattr(adapter, "request", observed)
    # Existing lexical matching uses OR: the correctly spelled word "item"
    # already returns both items, so spelling alternatives must abstain.
    existing = _correction(
        call(f, "/v2/search", {**payload, "suggest_corrections": True}),
        "results_present",
    )
    assert existing["items"] == baseline["items"]
    assert existing["item_total"] == baseline["item_total"] == 2
    assert len(searches) == 1
    assert any(
        clause.get("match", {}).get("title", {}).get("query") == payload["q"]
        for clause in searches[0]["query"]["bool"]["should"]
    )
    searches.clear()
    _correction(
        call(f, "/v2/search", {"q": "sharxd itxm", "suggest_corrections": True}),
        "no_candidate",
    )
    assert len(searches) == 1
    assert set(searches[0]["aggs"][AGGREGATION]["aggs"]) == {"t0", "t1"}


@pytest.mark.parametrize("mode", ["ambiguous", "overflow"])
def test_ambiguous_or_overflowing_visible_candidates_abstain(correction_catalog, mode):
    f = correction_catalog
    adapter = f["client"].app.state.search_engine
    generation = _generation(f)
    source = adapter.request(
        "GET", f"/{generation['physical_index']}/_doc/{identity(f['tenants'][0], 'a')}"
    ).json()["_source"]
    # Additional synthetic indexed-PIT documents exercise the bounded engine oracle.
    # The existing fixture owns and removes this entire physical index.
    for position in range(17 if mode == "overflow" else 1):
        item = f"correction-{position}"
        document = {
            **source,
            "item_id": item,
            "title": "shared item" if mode == "overflow" else "sharud item",
        }
        response = adapter.request(
            "PUT",
            f"/{generation['physical_index']}/_doc/{identity(f['tenants'][0], item)}",
            json=document,
        )
        assert response.status_code == 201, response.text
    adapter.request("POST", f"/{generation['physical_index']}/_refresh").raise_for_status()
    _correction(
        call(f, "/v2/search", {"q": "sharxd", "suggest_corrections": True}),
        "candidate_limit" if mode == "overflow" else "ambiguous",
    )


@pytest.mark.parametrize("mode", ["tenant", "count", "missing"])
def test_malformed_correction_candidates_fail_closed(correction_catalog, monkeypatch, mode):
    f = correction_catalog
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    changed = False

    def malformed(method, path, **kwargs):
        nonlocal changed
        response = original(method, path, **kwargs)
        if path == "/_search":
            payload = response.json()
            bucket = payload["aggregations"][AGGREGATION]["t0"]
            if mode == "tenant":
                bucket["candidates"]["hits"]["hits"][0]["_source"]["tenant_id"] = f["tenants"][1]
            elif mode == "count":
                bucket["doc_count"] += 1
            else:
                del bucket["candidates"]
            changed = True
            return httpx.Response(response.status_code, json=payload)
        return response

    monkeypatch.setattr(adapter, "request", malformed)
    response = call(f, "/v2/search", {"q": "sharxd", "suggest_corrections": True})
    assert changed and response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "SEARCH_UNAVAILABLE"


def test_paid_correction_price_replay_and_explicit_second_search(protected_customer, monkeypatch):
    env = protected_customer
    account = env["account"]
    payload = {"q": "ordinarx", "size": 1, "facet_groups": [{"id": "brand"}]}
    ordinary_price = _quote(env, account, "/v2/search", payload)
    enabled = {**payload, "suggest_corrections": True}
    correction_price = _quote(env, account, "/v2/search", enabled)
    assert correction_price["total_rial"] == ordinary_price["total_rial"]
    assert correction_price["components"] == ordinary_price["components"]
    cost = ordinary_price["total_rial"]
    first, key = _paid(env, account, "/v2/search", enabled, cost)
    _correction(
        first,
        "unique_single_edit",
        [{"q": "ordinary", "original": "ordinarx", "replacement": "ordinary"}],
    )
    assert _items(first) == [] and first.json()["item_total"] == 0
    adapter = env["client"].app.state.search_engine

    def forbidden(*args, **kwargs):
        raise AssertionError("An idempotent replay must not query the engine")

    with monkeypatch.context() as guarded:
        guarded.setattr(adapter, "request", forbidden)
        _replay(env, account, "/v2/search", enabled, first, key)
    corrected, corrected_key = _paid(env, account, "/v2/search", {**payload, "q": "ordinary"}, cost)
    assert _items(corrected) == ["a"] and corrected.json()["item_total"] == 3
    assert "query_correction" not in corrected.json()
    _replay(env, account, "/v2/search", {**payload, "q": "ordinary"}, corrected, corrected_key)
    if corrected.json()["context"]:
        _release(
            env,
            account,
            "/v2/search/contexts/release",
            {"context": corrected.json()["context"]["token"]},
        )
    assert _financial_state(env, account) == TOPUP - 2 * cost
