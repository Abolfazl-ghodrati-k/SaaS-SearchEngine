"""Real V2 text modes retain scope, bounded work, pinned pages and paid replay."""

import os
from copy import deepcopy

import pytest
from sqlalchemy import event, text
from test_acceptance import setup as setup
from test_contextual_facet_journeys import call
from test_customer_accounts import customer_env as customer_env
from test_indexing import indexing as indexing
from test_projection import projection as projection
from test_protected_customer_billing import (
    TOPUP,
    _financial_state,
    _items,
    _paid,
    _post,
    _quote,
    _rejected,
    _release,
    _replay,
)
from test_protected_customer_billing import protected_customer as protected_customer
from test_query_correction_journeys import _generation
from test_query_correction_journeys import correction_catalog as correction_catalog

from search_platform.indexing.document import identity

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)
MODES = ("all_words", "phrase", "last_prefix", "fuzzy")


def _value(response):
    assert response.status_code == 200, response.text
    return response.json()


def _search(f, query, mode="all_words", **extra):
    return _value(call(f, "/v2/search", {"q": query, "size": 4, "text_mode": mode, **extra}))


def _ids(value):
    return {item["item_id"] for item in value["items"]}


def _matching(mode, *, aliases=False, role="eligibility"):
    return {"mode": mode, "aliases_applied": aliases, "text_role": role}


def _documents(f, changes):
    """Mutate only the disposable fixture's owned physical index, then refresh."""
    adapter = f["client"].app.state.search_engine
    index = _generation(f)["physical_index"]
    for item, document in changes.items():
        response = adapter.request(
            "POST",
            f"/{index}/_update/{identity(f['tenants'][0], item)}",
            json={"doc": document},
        )
        assert response.status_code == 200, response.text
    adapter.request("POST", f"/{index}/_refresh").raise_for_status()


def _titles(f, **titles):
    _documents(f, {item: {"title": title} for item, title in titles.items()})


def _publish(f, candidate, expected, publication_id):
    response = call(
        f,
        "/v1/contextual-facet-policies/revisions",
        {
            "publication_id": publication_id,
            "expected_head_revision": expected,
            "candidate": candidate,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _aliases(f):
    candidate = deepcopy(f["contextual_candidate"])
    candidate.update(
        schema_version="1.1",
        revision=2,
        query_aliases=[{"id": "reviewed_common", "source": "مشترک", "alternatives": ["shared"]}],
    )
    _publish(f, candidate, 1, "matching-alias")
    return candidate


def test_default_or_strict_and_and_single_search_driver_budget(correction_catalog, monkeypatch):
    f = correction_catalog
    _titles(f, a="shared phone", b="shared galaxy", shared="other")
    payload = {"q": "shared phone", "size": 4}
    ordinary = _value(call(f, "/v2/search", payload))
    explicit_default = _value(call(f, "/v2/search", {**payload, "text_mode": "any_words"}))
    assert _ids(ordinary) == _ids(explicit_default) == {"a", "b"}
    assert ordinary["item_total"] == explicit_default["item_total"] == 2
    assert "text_matching" not in ordinary and "text_matching" not in explicit_default
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    engine = f["client"].app.state.engine
    searches, statements = [], []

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
        strict = _search(f, payload["q"], suggest_corrections=True)
    finally:
        event.remove(engine, "before_cursor_execute", sql)
    assert _ids(strict) == {"a"} and strict["item_total"] == 1
    assert strict["text_matching"] == _matching("all_words")
    assert strict["query_correction"] == {
        "status": "abstained",
        "reason": "unsupported_query",
        "automatic": False,
        "suggestions": [],
    }
    assert len(searches) == 1 and len(statements) == 7
    assert searches[0]["pit"]["id"]
    assert "query_correction" not in searches[0].get("aggs", {})
    assert strict["facets"][0]["buckets"] == [{"value": "brand", "count": 1}]


def test_phrase_is_ordered_analyzed_text_and_preserves_persian_normalization(correction_catalog):
    f = correction_catalog
    _titles(f, a="Shared Galaxy phone", b="Galaxy Shared phone", shared="other")
    assert _ids(_search(f, "shared galaxy")) == {"a", "b"}
    phrase = _search(f, "SHARED GALAXY", "phrase")
    assert _ids(phrase) == {"a"}
    assert phrase["text_matching"] == _matching("phrase")
    assert _ids(_search(f, "galaxy shared", "phrase")) == {"b"}
    _titles(f, a="گوشی سامسونگ", b="سامسونگ گوشی")
    # Arabic kaf/yeh fold through the pinned Persian analyzer; phrase matching
    # preserves analyzed word order rather than requiring byte-identical text.
    normalized = _search(f, "گوشي سامسونگ", "phrase")
    assert _ids(normalized) == {"a"}
    assert _ids(_search(f, "سامسونگ گوشي", "phrase")) == {"b"}


def test_prefix_expands_only_the_final_word_and_keeps_order(correction_catalog):
    f = correction_catalog
    _titles(f, a="galaxy phone", b="galaxy phonetic", shared="other")
    prefix = _search(f, "galaxy phon", "last_prefix")
    assert _ids(prefix) == {"a", "b"}
    assert prefix["text_matching"] == _matching("last_prefix")
    assert _ids(_search(f, "phon galaxy", "last_prefix")) == set()
    assert _ids(_search(f, "gala phone", "last_prefix")) == set()
    assert _ids(_search(f, "galaxy phone", "phrase")) == {"a"}


def test_fuzzy_has_two_word_one_edit_prefix_and_no_transposition_bounds(correction_catalog):
    f = correction_catalog
    _titles(f, a="shared galaxy camera", b="shared galaxy camxra", shared="other")
    fuzzy = _search(f, "sharxd galaxi camera", "fuzzy")
    assert _ids(fuzzy) == {"a"}
    assert fuzzy["text_matching"] == _matching("fuzzy")
    assert _ids(_search(f, "sharxd galaxi camxra", "fuzzy")) == {"b"}
    # A third eligible word receives ordinary analyzed matching, even when the
    # first two happen to be spelled correctly.
    for query in ("shared galaxy camerx", "xhared", "shazxd", "shraed"):
        assert _ids(_search(f, query, "fuzzy")) == set(), query


def test_fuzzy_never_repairs_numeric_model_codes_or_units(correction_catalog):
    f = correction_catalog
    _titles(f, a="shared A15 GB", b="shared A16 TB", shared="other")
    assert _ids(_search(f, "sharxd A15 GB", "fuzzy")) == {"a"}
    assert _ids(_search(f, "sharxd A17 GB", "fuzzy")) == set()
    assert _ids(_search(f, "sharxd A15 TB", "fuzzy")) == set()


@pytest.mark.parametrize("mode", MODES)
def test_modes_leave_original_keyword_identifier_clause_exact(correction_catalog, mode):
    f = correction_catalog
    _titles(f, a="unrelated", b="unrelated", shared="unrelated")
    result = _search(f, "shared", mode)
    assert _ids(result) == {"shared"} and result["item_total"] == 1
    assert result["text_matching"] == _matching(mode)
    assert _ids(_search(f, "shar", mode)) == set()


@pytest.mark.parametrize("mode", MODES)
def test_reviewed_aliases_apply_only_to_all_words_among_nondefault_modes(correction_catalog, mode):
    f = correction_catalog
    _aliases(f)
    _titles(f, a="shared galaxy phone", b="galaxy shared", shared="other")
    result = _search(f, "مشترک galaxy", mode)
    assert _ids(result) == ({"a", "b"} if mode == "all_words" else set())
    assert result["text_matching"] == _matching(mode, aliases=mode == "all_words")
    if mode == "all_words":
        assert result["query_interpretation"] == {
            "original_query": "مشترک galaxy",
            "expanded_queries": ["shared galaxy"],
            "alias_rule_ids": ["reviewed_common"],
        }
    else:
        assert "query_interpretation" not in result


def test_matching_mode_and_alias_policy_stay_pinned_on_hit_continuation(correction_catalog):
    f = correction_catalog
    candidate = _aliases(f)
    first = _search(
        f,
        "مشترک item",
        size=1,
        sort={"field": "identifier", "direction": "asc"},
        explore_facets=True,
    )
    assert _ids(first) == {"a"} and first["item_total"] == 2
    assert first["next_cursor"] and first["context"]
    assert first["text_matching"] == _matching("all_words", aliases=True)
    with f["admin"].connect() as connection:
        saved = connection.execute(
            text(
                "SELECT contextual_request FROM platform.indexed_search_session WHERE tenant_id=:t"
            ),
            {"t": f["tenants"][0]},
        ).scalar_one()
    assert saved["text_mode"] == "all_words"
    candidate["revision"] = 3
    candidate["query_aliases"][0]["alternatives"] = ["other"]
    _publish(f, candidate, 2, "matching-new-alias")
    cursor = {"cursor": first["next_cursor"]}
    response = call(f, "/v2/search", cursor)
    second = _value(response)
    assert _ids(second) == {"b"} and second["item_total"] == 2
    assert second["text_matching"] == first["text_matching"]
    assert second["query_interpretation"] == first["query_interpretation"]
    assert second["policy"] == first["policy"] and second["facets"] == first["facets"]
    assert call(f, "/v2/search", cursor).content == response.content
    for mode in ("any_words", "phrase", "all_words"):
        rejected = call(f, "/v2/search", {**cursor, "text_mode": mode})
        assert rejected.status_code == 400, rejected.text
    fresh = _search(f, "مشترک item")
    assert _ids(fresh) == set() and fresh["policy"]["revision"] == 3
    released = call(f, "/v2/search/contexts/release", {"context": first["context"]["token"]})
    assert released.status_code == 204, released.text


@pytest.mark.parametrize("mode", ["all_words", "phrase"])
def test_protected_identifiers_keep_strict_text_as_ranking_only(correction_catalog, mode):
    f = correction_catalog
    protected = [{"field": "identifier", "value": "a"}]
    result = _search(f, "unrelated words", mode, protected_identifiers=protected)
    assert _ids(result) == {"a"} and result["item_total"] == 1
    assert result["text_matching"] == _matching(mode, role="ranking")
    conflicting = _search(
        f,
        "unrelated words",
        mode,
        protected_identifiers=protected,
        filters=[{"field": "identifier", "operator": "equals", "value": "b"}],
    )
    assert _ids(conflicting) == set()


def test_strict_modes_keep_typed_source_and_same_offer_filter_semantics(correction_catalog):
    f = correction_catalog
    filters = [
        {"field": "price", "operator": "range", "value": {"lte": 1100}},
        {"field": "stock", "operator": "equals", "value": "in_stock"},
    ]
    extra = {"currency": "USD", "amount_scale": 2, "filters": filters}
    assert _ids(_search(f, "shared item", **extra)) == set()
    filters[0]["value"]["lte"] = 1300
    result = _search(f, "shared item", **extra)
    assert _ids(result) == {"a"} and result["selected_offers"] == {"a": "blue"}
    assert (
        _ids(
            _search(
                f,
                "shared item",
                "phrase",
                filters=[{"field": "source", "operator": "equals", "value": "missing"}],
            )
        )
        == set()
    )
    invalid = call(
        f,
        "/v2/search",
        {
            "q": "shared item",
            "text_mode": "all_words",
            "filters": [{"field": "price", "operator": "equals", "value": "1200"}],
        },
    )
    assert invalid.status_code == 400, invalid.text


def test_nondefault_mode_keeps_category_tenant_and_suppression_boundaries(correction_catalog):
    f = correction_catalog
    candidate = deepcopy(f["contextual_candidate"])
    candidate.update(
        revision=2,
        category_field="category",
        taxonomy={
            "id": "matching-shop",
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
    _publish(f, candidate, 1, "matching-scopes")
    _documents(
        f, {"a": {"category_direct_ids": ["phones"]}, "b": {"category_direct_ids": ["other"]}}
    )
    assert _ids(_search(f, "shared item", category_scopes=["phones"])) == {"a"}
    assert _ids(_search(f, "shared item", category_scopes=["other"])) == {"b"}
    adapter = f["client"].app.state.search_engine
    index = _generation(f)["physical_index"]
    document = adapter.request("GET", f"/{index}/_doc/{identity(f['tenants'][0], 'a')}").json()[
        "_source"
    ]
    foreign = adapter.request(
        "PUT",
        f"/{index}/_doc/{identity(f['tenants'][1], 'foreign')}",
        json={**document, "tenant_id": f["tenants"][1], "item_id": "foreign"},
    )
    assert foreign.status_code == 201, foreign.text
    adapter.request("POST", f"/{index}/_refresh").raise_for_status()
    try:
        with f["admin"].begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO platform.indexed_search_security(tenant_id,suppressed_items) VALUES(:t,ARRAY['a'])"
                ),
                {"t": f["tenants"][0]},
            )
        assert _ids(_search(f, "shared item", category_scopes=["phones"])) == set()
        assert _ids(_search(f, "shared item")) == {"b"}
    finally:
        with f["admin"].begin() as connection:
            connection.execute(
                text("DELETE FROM platform.indexed_search_security WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            )


def test_paid_modes_keep_prices_explicit_charge_replay_and_invalid_requests_free(
    protected_customer, monkeypatch
):
    env = protected_customer
    account = env["account"]
    payload = {"q": "ordinary title", "size": 1, "facet_groups": [{"id": "brand"}]}
    ordinary_price = _quote(env, account, "/v2/search", payload)
    for mode in MODES:
        matching_price = _quote(env, account, "/v2/search", {**payload, "text_mode": mode})
        assert matching_price["total_rial"] == ordinary_price["total_rial"]
        assert matching_price["components"] == ordinary_price["components"]
    cost = ordinary_price["total_rial"]
    enabled = {**payload, "text_mode": "all_words"}
    first, key = _paid(env, account, "/v2/search", enabled, cost)
    assert _items(first) == ["a"] and first.json()["item_total"] == 3
    assert first.json()["text_matching"] == _matching("all_words")
    adapter = env["client"].app.state.search_engine

    def forbidden(*args, **kwargs):
        raise AssertionError("Replay and schema rejection must not query the engine")

    with monkeypatch.context() as guarded:
        guarded.setattr(adapter, "request", forbidden)
        _replay(env, account, "/v2/search", enabled, first, key)
        before = _financial_state(env, account)
        conflict = _post(env, account, "/v2/search", {**payload, "text_mode": "phrase"}, key)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        assert _financial_state(env, account) == before
        for mode in ("last_prefix", "fuzzy"):
            _rejected(
                env,
                account,
                "/v2/search",
                {
                    **payload,
                    "text_mode": mode,
                    "protected_identifiers": [{"field": "sku", "value": "SKU-a"}],
                },
                code="SCHEMA_VALIDATION_FAILED",
            )
    selected, selected_key = _paid(
        env, account, "/v2/search", {**payload, "text_mode": "phrase"}, cost
    )
    assert _items(selected) == ["a"] and selected.json()["item_total"] == 3
    _replay(
        env,
        account,
        "/v2/search",
        {**payload, "text_mode": "phrase"},
        selected,
        selected_key,
    )
    for result in (first, selected):
        if result.json()["context"]:
            _release(
                env,
                account,
                "/v2/search/contexts/release",
                {"context": result.json()["context"]["token"]},
            )
    assert _financial_state(env, account) == TOPUP - 2 * cost
