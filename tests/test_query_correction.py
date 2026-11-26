"""Spelling alternatives preserve scope, identifiers and honest bounded abstention."""

from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from search_platform.contracts.contextual_facets import ContextualFirst, QueryCorrection
from search_platform.indexing.document import identity
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.query_correction import aggregation, one_edit, parse, plan, script


def artifact():
    return SimpleNamespace(
        search_contract=SimpleNamespace(fields=[SimpleNamespace(path="title", query_mode="match")])
    )


def payload(titles):
    hits = [
        {
            "_id": identity("tenant", str(i)),
            "_source": {
                "tenant_id": "tenant",
                "item_id": str(i),
                "incarnation": str(uuid4()),
                "canonical_revision": 1,
                "projection_revision": 1,
                "projection_hash": "sha256:" + "a" * 64,
                "title": title,
            },
        }
        for i, title in enumerate(titles)
    ]
    return {
        "timed_out": False,
        "_shards": {"failed": 0, "total": 1, "successful": 1},
        "aggregations": {
            "query_correction": {
                "t0": {
                    "doc_count": len(hits),
                    "candidates": {
                        "hits": {
                            "total": {"value": len(hits), "relation": "eq"},
                            "hits": hits[:16],
                        }
                    },
                }
            }
        },
    }


def correction(query, titles):
    tokens, reason = plan(artifact(), ContextualFirst(q=query, suggest_corrections=True))
    return parse(OpenSearch, payload(titles), "tenant", query, tokens, reason, 0)


@pytest.mark.parametrize(
    "word",
    [
        "12345",
        "A5300",
        "128GB",
        "inch",
        "اینچ",
        "گیگابایت",
        "sh",
        "سامsung",
        "SKU-code",
        "shar.ed",
        "a" * 33,
        "école",
    ],
)
def test_protected_words_never_become_targets(word):
    assert script(word) is None


@pytest.mark.parametrize(
    "left,right,expected",
    [
        ("sharxd", "shared", True),
        ("shard", "shared", True),
        ("samsung", "samsang", True),
        ("شیائومی", "شیاومی", True),
        ("shared", "shared", False),
        ("shraed", "shared", False),
        ("xhared", "shared", False),
        ("shxxed", "shared", False),
    ],
)
def test_one_edit_stable_prefix(left, right, expected):
    assert one_edit(left, right) is expected


def test_explicit_choices_and_default_contract_bytes():
    original = ContextualFirst(q="shared").model_dump(mode="json")
    assert "suggest_corrections" not in original
    assert (
        ContextualFirst(q="shared", suggest_corrections=False).model_dump(mode="json") == original
    )
    for value in ("true", 1, None, []):
        with pytest.raises(ValidationError):
            ContextualFirst(q="shared", suggest_corrections=value)
    with pytest.raises(ValidationError):
        QueryCorrection(status="suggested", reason="unique_single_edit", suggestions=[])
    request = ContextualFirst(
        q="sharxd", protected_identifiers=[{"field": "sku", "value": "shared"}]
    )
    assert plan(artifact(), request) == ([], "protected_query")


def test_original_spans_and_visible_unique_alternative():
    value = correction("sharxd", ["Shared phone", "shared accessory"])
    assert value == {
        "status": "suggested",
        "reason": "unique_single_edit",
        "automatic": False,
        "suggestions": [{"q": "Shared", "original": "sharxd", "replacement": "Shared"}],
    }
    query = "  sharxd\tA54/128GB  ".strip()
    tokens, reason = plan(artifact(), ContextualFirst(q=query))
    value = parse(OpenSearch, payload(["shared A54/128GB"]), "tenant", query, tokens, reason, 0)
    assert value["suggestions"][0]["q"] == "shared\tA54/128GB"
    assert correction("شیاومی", ["شیائومی"])["suggestions"][0]["q"] == "شیائومی"


def test_ambiguous_and_overflow_abstain():
    assert correction("sharxd", ["shared", "sharid"])["reason"] == "ambiguous"
    assert correction("sharxd", ["shared"] * 17)["reason"] == "candidate_limit"
    assert correction("sharxd", ["other"])["reason"] == "no_candidate"


def test_independent_alternatives_abstain_if_one_target_is_ambiguous():
    query = "sharxd phonx"
    tokens, reason = plan(artifact(), ContextualFirst(q=query))
    value = payload(["shared phonx"])
    correction = value["aggregations"]["query_correction"]
    correction["t1"] = payload(["sharxd phone"])["aggregations"]["query_correction"]["t0"]
    result = parse(OpenSearch, value, "tenant", query, tokens, reason, 0)

    assert result["reason"] == "unique_single_edit"
    assert [suggestion["q"] for suggestion in result["suggestions"]] == [
        "shared phonx",
        "sharxd phone",
    ]

    correction["t1"] = payload(["sharxd phone", "sharxd phono"])["aggregations"][
        "query_correction"
    ]["t0"]
    result = parse(OpenSearch, value, "tenant", query, tokens, reason, 0)

    assert result["reason"] == "ambiguous"
    assert result["suggestions"] == []


def test_scope_is_copied_and_only_lexical_selection_changes():
    scope = {
        "query": {
            "bool": {
                "should": [{"match": {"title": "sharxd"}}],
                "minimum_should_match": 1,
                "filter": [
                    {"term": {"tenant_id": "tenant"}},
                    {"term": {"brand_id": "visible"}},
                    {"nested": {"path": "offers", "query": {"term": {"offers.eligible": True}}}},
                ],
                "must_not": [{"terms": {"item_id": ["suppressed"]}}],
            }
        },
        "sort": [{"_score": "desc"}, {"item_id": "asc"}],
    }
    before = deepcopy(scope)
    tokens, _ = plan(artifact(), ContextualFirst(q="sharxd"))
    value = aggregation(scope, "sharxd", tokens)
    scoped = value["aggs"]["t0"]["filter"]["bool"]
    assert scoped["filter"] == scope["query"]["bool"]["filter"]
    assert scoped["must_not"] == scope["query"]["bool"]["must_not"]
    assert "should" not in scoped and "minimum_should_match" not in scoped
    assert scoped["must"][0]["match"]["title"]["max_expansions"] == 16
    assert scope == before


@pytest.mark.parametrize(
    "mutation", ["tenant", "identity", "partial", "timeout", "count", "duplicate"]
)
def test_malformed_or_incomplete_candidate_envelopes_fail_closed(mutation):
    value = payload(["shared", "shared"])
    bucket = value["aggregations"]["query_correction"]["t0"]
    hits = bucket["candidates"]["hits"]["hits"]
    if mutation == "tenant":
        hits[0]["_source"]["tenant_id"] = "foreign"
    elif mutation == "identity":
        hits[0]["_id"] = "wrong"
    elif mutation == "partial":
        value["_shards"]["successful"] = 0
    elif mutation == "timeout":
        value["timed_out"] = True
    elif mutation == "count":
        bucket["doc_count"] = True
    else:
        hits[1] = hits[0]
    tokens, reason = plan(artifact(), ContextualFirst(q="sharxd"))
    with pytest.raises(EngineFailure):
        parse(OpenSearch, value, "tenant", "sharxd", tokens, reason, 0)


def test_positive_results_do_not_change_or_offer_rewrites():
    tokens, reason = plan(artifact(), ContextualFirst(q="sharxd"))
    assert (
        parse(OpenSearch, {}, "tenant", "sharxd", tokens, reason, 1)["reason"] == "results_present"
    )
