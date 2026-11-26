"""Versioned reviewed aliases keep exact identity and facet predicates unchanged."""

import hashlib
from copy import deepcopy

import pytest
from pydantic import ValidationError
from test_contextual_facets_live import compiled, policy
from test_protected_identifiers import _artifact

from search_platform.configuration.contextual_facets import compile_policy, digest
from search_platform.configuration.contextual_facets_store import verified
from search_platform.configuration.query_aliases import compile_aliases
from search_platform.contracts.contextual_facets import (
    ContextualFacetPolicy,
    ContextualFirst,
    QueryAliasRule,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest, ProtectedIdentifier
from search_platform.search.contextual_facets import resolve, scoped_query
from search_platform.search.profile import compile_query
from search_platform.search.query_aliases import expand_query


def rule(source="سامسونگ", alternatives=None, id="brand", **kwargs):
    return QueryAliasRule(id=id, source=source, alternatives=alternatives or ["samsung"], **kwargs)


def test_legacy_policy_model_bytes_and_compiler_digest_are_frozen():
    artifact = compiled()
    legacy = policy(artifact)
    assert hashlib.sha256(legacy.model_dump_json().encode()).hexdigest() == (
        "c3612369dc063df67655f6759deff8b4614a0d1078a67553e07c869d32ae25aa"
    )
    assert digest(compile_policy(legacy, artifact)) == (
        "sha256:638a00ca290857e9c4b40c8ce0cbaf1ec736ca0d797efadb2b85de837da123fd"
    )
    assert "query_aliases" not in legacy.model_dump()
    with pytest.raises(ValidationError):
        ContextualFacetPolicy.model_validate({**legacy.model_dump(), "query_aliases": [rule()]})


def test_compiler_canonicalizes_reviewed_aliases_and_versions_without_mutating_legacy():
    artifact = compiled()
    raw = policy(artifact).model_dump()
    raw.update(schema_version="1.1", query_aliases=[rule("  SAMSUNG  ", ["سامسونگ"])])
    bundle = compile_policy(ContextualFacetPolicy.model_validate(raw), artifact)
    assert bundle["compiler_version"] == "1.1"
    assert bundle["normalized"]["query_aliases"] == [
        {"id": "brand", "source": "samsung", "alternatives": ["سامسونگ"]}
    ]
    assert (
        compile_policy(ContextualFacetPolicy.model_validate(bundle["normalized"]), artifact)
        == bundle
    )
    assert digest(bundle) != digest(compile_policy(policy(artifact), artifact))


@pytest.mark.parametrize(
    "source",
    [
        "A15",
        "15",
        "گوشی ۱۵",
        "wi-fi",
        "word\nword",
        "\ud800",
        "word\u200dword",
        "\u0301\u0302",
        "x",
    ],
)
def test_alias_rule_rejects_codes_numbers_controls_and_nonwords(source):
    with pytest.raises((AcceptanceError, ValidationError)):
        compile_aliases([rule(source)])


@pytest.mark.parametrize(
    "unit",
    ["GB", "GiB", "MB", "MiB", "TB", "TiB", "mm", "cm", "kg", "ml", "گیگ", "گیگابایت", "سانتی متر"],
)
def test_unit_aliases_and_unit_alternatives_are_rejected(unit):
    for candidate in (rule(unit), rule("capacity", [unit])):
        with pytest.raises(AcceptanceError):
            compile_aliases([candidate])


@pytest.mark.parametrize(
    "rules",
    [
        [rule(), rule(id="other")],
        [rule(), rule("phone", ["mobile"])],
        [rule("phone", ["PHONE"])],
        [rule("phone", ["mobile", "MOBILE"])],
        [rule("گوشی سامسونگ"), rule("گوشی\u200cسامسونگ", id="other")],
        [rule("phone", ["mobile"]), rule("mobile", ["phone"], id="other")],
    ],
)
def test_alias_rule_rejects_duplicate_normalized_identity_and_cycles(rules):
    with pytest.raises(AcceptanceError):
        compile_aliases(rules)


def test_combined_expansion_is_bounded_one_hop_and_preserves_original():
    rules = compile_aliases(
        [
            rule("mobile", ["phone", "handset"], id="mobile"),
            rule("سامسونگ", ["samsung", "galaxy"], id="brand"),
            rule("phone", ["telephone"], id="phone"),
        ]
    )
    expansion = expand_query("  Mobile سامسونگ A15  ", rules)
    assert expansion.queries == ("Mobile سامسونگ A15", "phone samsung A15", "handset galaxy A15")
    assert expansion.rule_ids == ("mobile", "brand")
    assert "telephone" not in " ".join(expansion.queries)
    assert expansion.interpretation() == {
        "original_query": "Mobile سامسونگ A15",
        "expanded_queries": ["phone samsung A15", "handset galaxy A15"],
        "alias_rule_ids": ["mobile", "brand"],
    }


def test_unicode_boundaries_and_longest_nonoverlap_phrase_selection():
    rules = compile_aliases(
        [
            rule("گوشی", ["phone"], id="short"),
            rule("گوشی سامسونگ", ["samsung phone"], id="long"),
        ]
    )
    assert expand_query("گوشی\u200cسامسونگ آبی", rules).queries == (
        "گوشی\u200cسامسونگ آبی",
        "samsung phone آبی",
    )
    for query in ("گوشیها", "گوشیِ", "xگوشی", "گوشی_سامسونگ"):
        assert expand_query(query, rules).queries == (query,)


@pytest.mark.parametrize(
    "query", ["سامسونگ-A15", "سامسونگ/Apple", "سامسونگ:A15", "سامسونگ15", "سامسونگ۱۵"]
)
def test_code_spans_never_rewritten(query):
    assert expand_query(query, compile_aliases([rule()])).queries == (query,)


def test_explicit_identifier_spans_and_unrelated_text_are_preserved():
    rules = compile_aliases([rule()])
    protected = [ProtectedIdentifier(field="model", value="سامسونگ")]
    assert expand_query("سامسونگ blue A15", rules, protected).queries == ("سامسونگ blue A15",)
    assert expand_query("سامسونگ blue A15", rules).queries[-1] == "samsung blue A15"


def test_matching_caps_at_eight_spans_without_building_cartesian_products():
    query = " ".join(["phone"] * 9)
    expansion = expand_query(query, compile_aliases([rule("phone", ["mobile", "handset"])]))
    assert len(expansion.queries) == 3
    assert expansion.queries[1] == " ".join(["mobile"] * 8 + ["phone"])
    assert expansion.queries[2] == " ".join(["handset"] * 8 + ["phone"])
    assert expansion.rule_ids == ("brand",)


def test_expanded_queries_remain_inside_request_character_limit():
    original = "phone " + "x" * 250
    assert len(original) == 256
    expansion = expand_query(original, compile_aliases([rule("phone", ["telephone"])]))
    assert expansion.queries == (original,)
    assert expansion.interpretation() is None


def test_casefold_expansions_remain_nfc_and_retain_original_offsets():
    rules = compile_aliases([rule("Straße", ["Οΐνος"]), rule("Οΐνος", ["wine"], id="wine")])
    expansion = expand_query("STRASSE A15", rules)
    assert expansion.queries == ("STRASSE A15", "οΐνοσ A15")
    compile_query(
        _artifact(),
        ProfileSearchRequest(q=expansion.queries[0]),
        "tenant",
        analyzed_alternatives=expansion.queries[1:],
    )
    assert expand_query("Straße A15", rules).queries == ("Straße A15", "οΐνοσ A15")


def test_alias_section_and_rule_count_bounds():
    def letters(number):
        return chr(97 + number // 26) + chr(97 + number % 26)

    many = [rule("word" + letters(i), ["other"], id="rule_" + str(i)) for i in range(256)]
    assert len(compile_aliases(many)) == 256
    with pytest.raises(AcceptanceError):
        compile_aliases([*many, rule("additional", id="extra")])
    oversized = [
        rule(
            "word" + letters(i) + "a" * 120,
            ["b" * 128, "c" * 128],
            id="rule_" + str(i),
            review_reference="r" * 128,
        )
        for i in range(256)
    ]
    with pytest.raises(AcceptanceError):
        compile_aliases(oversized)


def test_analyzed_expansion_does_not_change_keyword_identity_or_filters():
    artifact = _artifact()
    request = ProfileSearchRequest(
        q="سامسونگ A15",
        protected_identifiers=[ProtectedIdentifier(field="sku", value="SKU-001/A.2")],
        filters=[{"field": "brand", "operator": "equals", "value": "original-brand"}],
    )
    baseline, _, baseline_fingerprint = compile_query(artifact, request, "tenant")
    expanded, _, expanded_fingerprint = compile_query(
        artifact, request, "tenant", analyzed_alternatives=["samsung A15"]
    )
    before = baseline["query"]["bool"]
    after = expanded["query"]["bool"]
    assert before["filter"] == after["filter"]
    assert before["minimum_should_match"] == after["minimum_should_match"] == 0

    def terms(value):
        if isinstance(value, dict):
            return ([value["term"]] if "term" in value else []) + [
                entry for nested in value.values() for entry in terms(nested)
            ]
        if isinstance(value, list):
            return [entry for nested in value for entry in terms(nested)]
        return []

    assert terms(before) == terms(after)
    assert {"match": {"title": {"query": "سامسونگ A15", "boost": 1.0}}} in after["should"]
    assert {"match": {"title": {"query": "samsung A15", "boost": 1.0}}} in after["should"]
    assert expanded_fingerprint != baseline_fingerprint


def test_scoped_query_reuses_expanded_base_with_identical_facet_and_category_binding():
    artifact = compiled()
    raw = policy(artifact).model_dump()
    raw.update(schema_version="1.1", query_aliases=[rule()])
    bundle = compile_policy(ContextualFacetPolicy.model_validate(raw), artifact)
    request = ContextualFirst(q="سامسونگ", category_scopes=["devices"])
    profile, normalized, binding, groups = resolve(artifact, bundle, request)
    body = scoped_query(artifact, profile, "tenant", bundle, normalized)
    assert body["query"]["bool"]["filter"][-1] == {
        "terms": {"category_direct_ids": ["devices", "phones"]}
    }
    assert [
        c["match"]["title"]["query"] for c in body["query"]["bool"]["should"] if "match" in c
    ] == ["سامسونگ", "samsung"]
    legacy_bundle = compile_policy(policy(artifact), artifact)
    _, legacy_normalized, legacy_binding, legacy_groups = resolve(artifact, legacy_bundle, request)
    assert normalized == legacy_normalized
    assert binding == legacy_binding
    assert groups == legacy_groups


def test_stored_version_and_normalized_alias_tampering_fail_closed():
    artifact = compiled()
    raw = policy(artifact).model_dump()
    raw.update(schema_version="1.1", query_aliases=[rule()])
    bundle = compile_policy(ContextualFacetPolicy.model_validate(raw), artifact)
    row = {
        "compiler_version": "1.1",
        "schema_version": "1.1",
        "bundle": bundle,
        "compiled_semantic_digest": raw["compiled_semantic_digest"],
        "policy_digest": digest(bundle),
        "compilation_id": raw["compilation_id"],
        "revision": 1,
    }
    assert verified(row, artifact) == bundle
    for changed in (
        {**row, "compiler_version": "1.0"},
        {**row, "schema_version": "1.0"},
        {**row, "bundle": {**bundle, "normalized": {**raw, "query_aliases": [{"bad": "rule"}]}}},
    ):
        with pytest.raises(AcceptanceError) as error:
            verified(changed, artifact)
        assert error.value.error.code == "CONTEXTUAL_POLICY_INTEGRITY_FAILURE"
    changed = deepcopy(bundle)
    changed["normalized"]["query_aliases"][0]["alternatives"] = ["other"]
    with pytest.raises(AcceptanceError):
        verified({**row, "bundle": changed}, artifact)
