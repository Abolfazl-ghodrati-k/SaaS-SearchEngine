"""Policy-driven gating and strict exact parser semantics before adapter I/O."""

from copy import deepcopy

import pytest
from pydantic import TypeAdapter, ValidationError
from test_contextual_facets_live import compiled, policy

from search_platform.configuration.contextual_facets import compile_policy
from search_platform.contracts.contextual_facets import ContextualFirst, ContextualRequest
from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.search.contextual_facets import aggregation, parse, resolve, scoped_query


def prepared(**kwargs):
    artifact = compiled()
    bundle = compile_policy(policy(artifact), artifact)
    request = ContextualFirst(q="shared", **kwargs)
    profile, normalized, binding, groups = resolve(artifact, bundle, request)
    return bundle, binding, groups, scoped_query(artifact, profile, "tenant", bundle, normalized)


def test_broad_has_no_attribute_aggregations_and_multiple_scopes_are_real_union():
    bundle, binding, groups, body = prepared()
    assert [g["id"] for g in groups] == ["category", "brand"]
    assert "attributes" not in str([aggregation(g, bundle["members"]) for g in groups])
    assert binding["profile"] is None
    assert not any("category_direct_ids" in c for c in body["query"]["bool"]["filter"])
    bundle, binding, groups, body = prepared(category_scopes=["devices"])
    assert body["query"]["bool"]["filter"][-1] == {
        "terms": {"category_direct_ids": ["devices", "phones"]}
    }
    assert [g["id"] for g in groups] == ["category", "brand", "color", "waterproof"]
    assert binding["profile"] == "devices"


@pytest.mark.parametrize(
    "inputs,code",
    [
        ({"category_scopes": ["missing"]}, "FACET_CATEGORY_INVALID"),
        (
            {"filters": [{"field": "color", "operator": "equals", "value": "a"}]},
            "FACET_CATEGORY_REQUIRED",
        ),
        ({"facet_groups": [{"id": "color"}]}, "FACET_CATEGORY_REQUIRED"),
        ({"category_scopes": ["devices"], "profile_id": "wrong"}, "FACET_PROFILE_MISMATCH"),
        (
            {"filters": [{"field": "category", "operator": "equals", "value": "devices"}]},
            "FACET_CATEGORY_INVALID",
        ),
        (
            {
                "facet_groups": [{"id": "waterproof"}],
                "category_scopes": ["devices"],
                "filters": [{"field": "waterproof", "operator": "equals", "value": True}],
            },
            None,
        ),
        (
            {"facet_groups": [{"id": "waterproof", "limit": 1}], "category_scopes": ["devices"]},
            "INVALID_SEARCH_REQUEST",
        ),
    ],
)
def test_context_errors_and_boolean_selection(inputs, code):
    if code:
        with pytest.raises(AcceptanceError) as e:
            prepared(**inputs)
        assert e.value.error.code == code
    else:
        _, _, groups, _ = prepared(**inputs)
        assert groups[0]["selected"] == [True]


@pytest.mark.parametrize(
    "body",
    [
        {"cursor": "a", "q": "changed"},
        {"q": "shared", "profile": {}},
        {"cursor": "a", "after": {"value": "x"}},
        {"q": "shared", "facet_groups": [{"id": "brand", "limit": 21}]},
        {"q": "shared", "category_scopes": ["a", "a"]},
    ],
)
def test_union_rejects_override_and_unknown_fields(body):
    with pytest.raises(ValidationError):
        TypeAdapter(ContextualRequest).validate_python(body)


def test_exact_nested_counts_use_reverse_nested_and_configured_boolean_order():
    bundle, _, groups, _ = prepared(category_scopes=["devices"])
    g = groups[-1]
    result, after = parse(
        g,
        {
            "typed": {
                "window": {
                    "buckets": {
                        "v1": {"doc_count": 30, "items": {"doc_count": 0}},
                        "v0": {"doc_count": 60, "items": {"doc_count": 2}},
                    }
                }
            }
        },
        2,
    )
    assert result["buckets"] == [{"value": True, "count": 2}, {"value": False, "count": 0}]
    assert result["complete"] and result["completion_reason"] == "fixed_domain" and after is None
    bad = deepcopy(
        {"typed": {"window": {"buckets": {"v0": {"doc_count": 1}, "v1": {"doc_count": 0}}}}}
    )
    with pytest.raises(EngineFailure):
        parse(g, bad, 2)


@pytest.mark.parametrize(
    "buckets,after,complete",
    [
        ([{"key": {"value": "a"}, "doc_count": 1}], {"value": "b"}, False),
        ([], {"value": "c"}, True),
        ([{"key": {"value": "a"}, "doc_count": 1}], None, True),
    ],
)
def test_engine_after_key_and_empty_terminal(buckets, after, complete):
    _, _, groups, _ = prepared()
    raw = {"window": {"buckets": buckets}}
    if after is not None:
        raw["window"]["after_key"] = after
    result, boundary = parse(groups[1], raw, 2)
    assert result["complete"] == complete and boundary == after


@pytest.mark.parametrize(
    "raw",
    [
        {
            "window": {
                "buckets": [
                    {"key": {"value": "b"}, "doc_count": 1},
                    {"key": {"value": "a"}, "doc_count": 1},
                ]
            }
        },
        {"window": {"buckets": [{"key": {"value": True}, "doc_count": 1}]}},
        {"window": {"buckets": [{"key": {"value": "a"}, "doc_count": True}]}},
        {"window": {"buckets": [], "after_key": {"value": "a"}}},
    ],
)
def test_bad_sibling_rejects_entire_result(raw):
    _, _, groups, _ = prepared()
    with pytest.raises(EngineFailure):
        parse(groups[1], raw, 2, after={"value": "a"})
