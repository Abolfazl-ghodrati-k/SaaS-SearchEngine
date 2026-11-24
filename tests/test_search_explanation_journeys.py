"""Real search explanations preserve retrieval, pagination, and paid replay."""

import os
from copy import deepcopy

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import event
from test_acceptance import setup as setup
from test_contextual_facet_journeys import call
from test_customer_accounts import customer_env as customer_env
from test_indexing import indexing as indexing
from test_projection import projection as projection
from test_protected_customer_billing import TOPUP, _financial_state, _paid, _quote, _replay
from test_protected_customer_billing import protected_customer as protected_customer
from test_query_correction_journeys import correction_catalog as correction_catalog
from test_text_matching_journeys import _aliases, _publish

from search_platform.infrastructure.tracing import Runtime

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def _value(response):
    assert response.status_code == 200, response.text
    return response.json()


def test_same_search_explains_spelling_and_scoped_empty_results(correction_catalog, monkeypatch):
    f = correction_catalog
    payload = {"q": "sharxd", "size": 4}
    baseline = _value(call(f, "/v2/search", payload))
    assert baseline["search_explanation"] == {
        "version": "1.0",
        "text_mode": "any_words",
        "text_role": "eligibility",
        "analyzed_matching": True,
        "aliases_applied": False,
        "protected_identifiers": False,
        "structured_filters": False,
        "category_scope": False,
        "outcome": "empty",
        "correction_reason": "not_requested",
    }
    assert "query_correction" not in baseline and "text_matching" not in baseline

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
        value = _value(call(f, "/v2/search", {**payload, "suggest_corrections": True}))
    finally:
        event.remove(engine, "before_cursor_execute", sql)
    assert len(searches) == 1 and len(statements) == 7
    assert value["search_explanation"] == {
        **baseline["search_explanation"],
        "correction_reason": "unique_single_edit",
    }
    assert value["query_correction"]["suggestions"] == [
        {"q": "shared", "original": "sharxd", "replacement": "shared"}
    ]
    assert value["items"] == baseline["items"] == []
    assert value["item_total"] == 0 and value["facets"] == baseline["facets"]

    scoped = _value(
        call(
            f,
            "/v2/search",
            {
                **payload,
                "suggest_corrections": True,
                "filters": [{"field": "brand", "operator": "equals", "value": "missing"}],
            },
        )
    )
    assert scoped["search_explanation"] == {
        **baseline["search_explanation"],
        "structured_filters": True,
        "correction_reason": "no_candidate",
    }
    assert scoped["query_correction"]["suggestions"] == []


def test_first_page_explains_alias_mode_and_keeps_existing_continuations(correction_catalog):
    f = correction_catalog
    _aliases(f)
    first = _value(
        call(
            f,
            "/v2/search",
            {"q": "مشترک", "size": 1, "text_mode": "all_words"},
        )
    )
    # The reviewed alternative matches analyzed titles only. The third product
    # matches "shared" as an exact identifier under the unexpanded request.
    assert first["item_total"] == 2
    assert first["search_explanation"] == {
        "version": "1.0",
        "text_mode": "all_words",
        "text_role": "eligibility",
        "analyzed_matching": True,
        "aliases_applied": True,
        "protected_identifiers": False,
        "structured_filters": False,
        "category_scope": False,
        "outcome": "matches",
        "correction_reason": "not_requested",
    }
    assert first["query_interpretation"]["expanded_queries"] == ["shared"]
    assert first["next_cursor"]
    hits = _value(call(f, "/v2/search", {"cursor": first["next_cursor"]}))
    assert "search_explanation" not in hits
    assert hits["text_matching"] == first["text_matching"]
    assert hits["query_interpretation"] == first["query_interpretation"]
    assert {result["items"][0]["item_id"] for result in (first, hits)} == {"a", "b"}

    facet_source = _value(call(f, "/v2/search", {"q": "shared", "size": 4, "explore_facets": True}))
    facet_cursor = facet_source["facets"][0]["more_cursor"]
    assert facet_cursor
    facets = _value(call(f, "/v2/search/facets/more", {"cursor": facet_cursor}))
    assert "search_explanation" not in facets
    for result in (first, facet_source):
        released = call(f, "/v2/search/contexts/release", {"context": result["context"]["token"]})
        assert released.status_code == 204, released.text

    phrase = _value(
        call(
            f,
            "/v2/search",
            {"q": "مشترک", "text_mode": "phrase", "suggest_corrections": True},
        )
    )
    assert phrase["search_explanation"] == {
        **first["search_explanation"],
        "text_mode": "phrase",
        "aliases_applied": False,
        "outcome": "empty",
        "correction_reason": "unsupported_query",
    }
    assert "query_interpretation" not in phrase
    assert phrase["query_correction"]["reason"] == "unsupported_query"


def test_exact_identity_and_category_have_distinct_flags(correction_catalog):
    f = correction_catalog
    candidate = deepcopy(f["contextual_candidate"])
    candidate.update(
        revision=2,
        category_field="category",
        taxonomy={
            "id": "explanation-shop",
            "revision": "1",
            "nodes": [{"id": "phones", "parent": None, "priority": 1}],
        },
        scopes=[
            {
                "id": "phones",
                "root_category_id": "phones",
                "include_descendants": False,
                "profile_id": None,
                "attribute_filter_fields": [],
                "facets": [],
                "default_facets": [],
            }
        ],
    )
    _publish(f, candidate, 1, "explanation-scope")
    payload = {
        "q": "nonmatching words",
        "protected_identifiers": [{"field": "identifier", "value": "a"}],
        "suggest_corrections": True,
    }
    matching = _value(call(f, "/v2/search", payload))
    assert [item["item_id"] for item in matching["items"]] == ["a"]
    assert matching["search_explanation"] == {
        "version": "1.0",
        "text_mode": "any_words",
        "text_role": "ranking",
        "analyzed_matching": True,
        "aliases_applied": False,
        "protected_identifiers": True,
        "structured_filters": False,
        "category_scope": False,
        "outcome": "matches",
        "correction_reason": "results_present",
    }
    scoped = _value(
        call(
            f,
            "/v2/search",
            {
                **payload,
                "category_scopes": ["phones"],
                "filters": [{"field": "identifier", "operator": "equals", "value": "b"}],
            },
        )
    )
    assert scoped["items"] == [] and scoped["item_total"] == 0
    assert scoped["search_explanation"] == {
        **matching["search_explanation"],
        "structured_filters": True,
        "category_scope": True,
        "outcome": "empty",
        "correction_reason": "protected_query",
    }
    assert scoped["query_correction"]["suggestions"] == []


def test_search_explanations_require_authenticated_v2_search(correction_catalog):
    f = correction_catalog
    payload = {"q": "shared", "size": 4}
    unauthenticated = f["client"].post("/v2/search", json=payload)
    assert unauthenticated.status_code == 401, unauthenticated.text
    assert "search_explanation" not in unauthenticated.json()
    legacy = _value(call(f, "/v1/search", payload))
    assert "search_explanation" not in legacy


def test_paid_search_replays_explanation_bytes_without_engine_io(protected_customer, monkeypatch):
    env = protected_customer
    account = env["account"]
    payload = {"q": "ordinarx", "size": 1, "facet_groups": [{"id": "brand"}]}
    with_correction = {**payload, "suggest_corrections": True}
    ordinary = _quote(env, account, "/v2/search", payload)
    aided = _quote(env, account, "/v2/search", with_correction)
    assert aided["total_rial"] == ordinary["total_rial"]
    assert aided["components"] == ordinary["components"]
    cost = ordinary["total_rial"]
    exporter = InMemorySpanExporter()
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    runtime = Runtime(provider, provider.get_tracer(__name__))

    def forbidden(*args, **kwargs):
        raise AssertionError("Search replay must reuse the stored response")

    try:
        with monkeypatch.context() as tracing:
            tracing.setattr(env["client"].app.state, "trace_runtime", runtime)
            first, key = _paid(env, account, "/v2/search", with_correction, cost)
            with monkeypatch.context() as guarded:
                guarded.setattr(env["client"].app.state.search_engine, "request", forbidden)
                _replay(env, account, "/v2/search", with_correction, first, key)
        original_span, replay_span = [
            span
            for span in exporter.get_finished_spans()
            if span.name == "http.request"
            and (span.attributes or {}).get("http.route") == "/v2/search"
        ]
    finally:
        runtime.close()

    value = _value(first)
    assert value["items"] == []
    assert value["search_explanation"]["correction_reason"] == "unique_single_edit"
    assert value["search_explanation"]["outcome"] == "empty"
    assert value["query_correction"]["suggestions"][0]["q"] == "ordinary"
    assert _financial_state(env, account) == TOPUP - cost
    original_attributes = original_span.attributes or {}
    replay_attributes = replay_span.attributes or {}
    assert original_attributes["http.response.status_code"] == 200
    assert replay_attributes["http.response.status_code"] == 200
    assert original_attributes["search.explanation.correction_reason"] == "unique_single_edit"
    assert original_attributes["search.explanation.outcome"] == "empty"
    assert not any(key.startswith("search.explanation.") for key in replay_attributes)
    for span in (original_span, replay_span):
        serialized = span.to_json()
        assert payload["q"] not in serialized
        assert value["query_correction"]["suggestions"][0]["q"] not in serialized
        assert account["access_token"] not in serialized
