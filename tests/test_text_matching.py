"""Explicit text modes preserve default bytes, identity clauses and bounded work."""

from copy import deepcopy

import pytest
from test_protected_identifiers import _artifact

from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest, ProtectedIdentifier
from search_platform.search.profile import compile_query
from search_platform.search.query_correction import plan
from search_platform.search.text_matching import expansion


def _title(body, kind):
    return next(
        value[kind]["title"]
        for value in body["query"]["bool"]["should"]
        if kind in value and "title" in value[kind]
    )


def test_default_body_and_fingerprint_are_unchanged():
    artifact = _artifact()
    request = ProfileSearchRequest(q="كابل ۰۰۱", size=3)
    implicit = compile_query(artifact, request, "owner")
    assert compile_query(artifact, request, "owner", text_mode="any_words") == implicit
    body = implicit[0]
    assert _title(body, "match") == {"query": "كابل ۰۰۱", "boost": 1.0}


@pytest.mark.parametrize("mode", ["all_words", "phrase", "last_prefix", "fuzzy"])
def test_exact_keywords_and_scope_never_receive_text_expansion(mode):
    artifact = _artifact()
    request = ProfileSearchRequest(
        q="Samsung phone", filters=[{"field": "brand", "operator": "equals", "value": "brand"}]
    )
    ordinary = compile_query(artifact, request, "owner")[0]
    actual = compile_query(artifact, request, "owner", text_mode=mode)[0]
    assert actual["query"]["bool"]["filter"] == ordinary["query"]["bool"]["filter"]
    assert actual["sort"] == ordinary["sort"]
    exact = [clause for clause in actual["query"]["bool"]["should"] if "term" in clause]
    assert exact == [clause for clause in ordinary["query"]["bool"]["should"] if "term" in clause]
    assert all(next(iter(clause["term"].values()))["value"] == request.q for clause in exact)


def test_phrase_prefix_and_all_words_have_explicit_order_and_expansion_bounds():
    artifact = _artifact()
    request = ProfileSearchRequest(q="galaxy phon")
    strict = compile_query(artifact, request, "owner", text_mode="all_words")[0]
    assert _title(strict, "match")["operator"] == "and"
    phrase = compile_query(artifact, request, "owner", text_mode="phrase")[0]
    assert _title(phrase, "match_phrase")["slop"] == 0
    prefix = compile_query(artifact, request, "owner", text_mode="last_prefix")[0]
    assert _title(prefix, "match_phrase_prefix") == {
        "query": "galaxy phon",
        "boost": 1.0,
        "slop": 0,
        "max_expansions": 16,
    }


def test_fuzzy_budget_is_positional_and_codes_units_and_zwnj_remain_exact():
    artifact = _artifact()
    request = ProfileSearchRequest(q="A15 GB word\u200cword camera camera camera")
    body = compile_query(artifact, request, "owner", text_mode="fuzzy")[0]
    terms = next(
        value["bool"]["must"]
        for value in body["query"]["bool"]["should"]
        if "bool" in value and "title" in value["bool"]["must"][0]["match"]
    )
    parameters = [term["match"]["title"] for term in terms]
    assert [p["query"] for p in parameters] == request.q.split()
    assert [i for i, p in enumerate(parameters) if "fuzziness" in p] == [3, 4]
    for p in parameters[3:5]:
        assert p["fuzziness"] == 1 and p["prefix_length"] == 2 and p["max_expansions"] == 16
        assert p["fuzzy_transpositions"] is False
    assert all(p["operator"] == "and" for p in parameters)


@pytest.mark.parametrize("mode", ["all_words", "phrase"])
def test_explicit_identifiers_keep_text_ranking_only(mode):
    request = ProfileSearchRequest(
        q="unrelated words", protected_identifiers=[ProtectedIdentifier(field="sku", value="A15")]
    )
    body = compile_query(_artifact(), request, "owner", text_mode=mode)[0]
    assert body["query"]["bool"]["minimum_should_match"] == 0
    assert {"term": {"identifiers": "A15"}} in body["query"]["bool"]["filter"]
    for approximate in ("last_prefix", "fuzzy"):
        with pytest.raises(AcceptanceError):
            compile_query(_artifact(), request, "owner", text_mode=approximate)


def test_reviewed_expansion_only_changes_word_modes():
    rules = [{"id": "brand", "source": "مشترک", "alternatives": ["shared"]}]
    snapshot = deepcopy(rules)
    for mode in ("any_words", "all_words"):
        value = expansion("مشترک phone", rules, [], mode)
        assert value.queries == ("مشترک phone", "shared phone")
        assert value.interpretation()["alias_rule_ids"] == ["brand"]
    for mode in ("phrase", "last_prefix", "fuzzy"):
        value = expansion("مشترک phone", rules, [], mode)
        assert value.queries == ("مشترک phone",) and value.interpretation() is None
    assert rules == snapshot


@pytest.mark.parametrize("mode", ["all_words", "phrase", "last_prefix", "fuzzy"])
def test_nondefault_modes_do_not_build_spelling_suggestion_work(mode):
    request = ContextualFirst(q="sharxd phone", text_mode=mode, suggest_corrections=True)
    assert plan(_artifact(), request) == ([], "unsupported_query")
