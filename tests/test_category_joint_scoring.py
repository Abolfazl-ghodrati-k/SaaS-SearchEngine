"""Focused category and attribute disambiguation checks for Phase 5."""

import json

import pytest
from test_category_lexical_resolver import infer, named_catalog
from test_category_profiles import alias, build, product, reload_changed
from test_category_ranking import select
from test_category_resolver import snapshot

from search_platform.category_intelligence.lexical_resolver import (
    LexicalResolverPolicy,
    PersianCategoryResolver,
)
from search_platform.category_intelligence.profile_store import (
    load_profile_bundle,
    write_profile_bundle,
)
from search_platform.category_intelligence.profiles import (
    ProfileArtifactError,
    ProfileBuildError,
    ProfileBuildLimits,
    ProfileRecipe,
    artifact_bytes,
)
from search_platform.category_intelligence.ranking import apply_boost
from search_platform.category_intelligence.vocabulary import ProductTypeRule
from search_platform.contracts.contextual_facets import ContextualFirst


def make_bundle(rows, *, tenant="tenant-a", **kwargs):
    nodes = named_catalog(
        "چادر بازی کودک", "اقامت", "منسوجات", "بازی رایانه ای"
    ).snapshot.taxonomy.nodes
    context = snapshot(tenant, nodes=nodes)
    items = [
        product(context, f"p{i}-{j}", title=title, categories=(f"node-{number}",))
        for i, (number, title, count) in enumerate(rows)
        for j in range(count)
    ]
    return build(context, items, **kwargs)


@pytest.fixture(scope="module")
def tents():
    return make_bundle([(1, "چادر بازی کودک", 3), (2, "چادر سفری ۶نفره", 5), (3, "پارچه چادر", 4)])


@pytest.mark.parametrize(
    "text", ["چادر ۴ نفره", "چادر ۴نفره", "چادر ٤‌نفره", "چادر 4نفره", "۴ نفری چادر"]
)
def test_quantity_disambiguates_without_rewriting_search_or_requiring_exact_stock(tents, text):
    result = infer(tents, text)
    assert result.status == "predicted"
    assert result.candidates[0].category_id == "node-2"
    assert result.candidates[0].reasons == ("category_profile",)
    plan = select(tents, ContextualFirst(q=text))
    assert plan.category_ids == ("node-2",)
    original = {"match": {"title": text}}
    boosted = apply_boost({"query": original}, plan)
    assert (
        boosted["query"]["bool"]["must"][0]["function_score"]["query"]["script_score"]["query"]
        == original
    )


@pytest.mark.parametrize("text", ["چادر بازی", "چادر بازی کودک", "چادر بازی کودک ۴نفره"])
def test_qualified_label_beats_partial_heads(tents, text):
    assert select(tents, ContextualFirst(q=text)).category_ids == ("node-1",)


@pytest.mark.parametrize(
    "text",
    [
        "چادر",
        "۴ نفره",
        "۴نفره",
        "چادر ناشناخته ۴نفره",
        "چراغ آویز چادر ۴ نفره",
        "چادر ۴لیتری",
        "چادر بدون ۴ نفره",
    ],
)
def test_no_priority_for_ambiguous_missing_or_unrelated_evidence(tents, text):
    assert select(tents, ContextualFirst(q=text)) is None


@pytest.mark.parametrize(
    ("title", "query"),
    [
        ("مخزن ۰٫۵لیتری", "مخزن ۲ لیتر"),
        ("مخزن ۵۰۰ میلی‌لیتر", "مخزن 250ml"),
        ("مخزن 500ML", "مخزن ۲۵۰میلی لیتر"),
        ("تابلو 30x40cm", "تابلو ۲۰ × ۳۰ سانتی‌متر"),
        ("تابلو ۲۰ سانتیمتری", "تابلو ۲۰cm"),
    ],
)
def test_other_products_and_units_can_use_evidence_without_any_label_match(title, query):
    bundle = make_bundle([(3, title, 4)])
    assert select(bundle, ContextualFirst(q=query)).category_ids == ("node-3",)


def test_same_term_and_unit_in_separate_titles_and_model_codes_do_not_count():
    bundle = make_bundle([(2, "چادر مسافرتی", 5), (2, "زیرانداز ۴ نفره", 7), (2, "چادر X4نفره", 6)])
    assert select(bundle, ContextualFirst(q="چادر ۴ نفره")) is None
    assert {row.term for row in bundle.artifact.measured_terms} == {"زیرانداز"}


def test_only_independently_supported_interpretations_compete():
    bundle = make_bundle([(2, "چادر ۲ نفره", 4), (3, "چادر ۳نفره", 5)])
    result = infer(bundle, "چادر ۴ نفره")
    assert result.status == "ambiguous"
    assert {c.category_id for c in result.candidates} == {"node-2", "node-3"}
    assert select(bundle, ContextualFirst(q="چادر ۴ نفره")) is None
    sparse = make_bundle([(2, "چادر چادر ۴ نفره ۶ نفره", 2)])
    assert select(sparse, ContextualFirst(q="چادر ۴نفره")) is None


def test_tenant_binding_and_budgets_limit_product_candidates(tents):
    other = make_bundle([(3, "چادر ۳ نفره", 4)], tenant="tenant-b")
    provider = PersianCategoryResolver([tents, other])
    for bundle, expected in ((tents, "node-2"), (other, "node-3")):
        result = infer(bundle, "چادر ۴نفره", provider)
        assert [c.category_id for c in result.candidates] == [expected]
    for policy in [
        LexicalResolverPolicy(max_candidate_visits=1),
        LexicalResolverPolicy(max_candidates=1),
    ]:
        limited = PersianCategoryResolver([tents], policy=policy)
        assert infer(tents, "چادر ۴ نفره", limited).reason == "insufficient_evidence"
    assert infer(tents, "چادر ۴نفره", protected_identifier=True).reason == "protected_identifier"
    assert (
        infer(tents, "چادر ۴نفره", explicit_category_ids=("node-1",)).reason == "explicit_category"
    )


def test_numeric_evidence_competes_with_an_exact_label_or_reviewed_alias_and_rule():
    context = named_catalog("مخزن", "آب رسانی", "تجهیزات").snapshot
    bundle = build(
        context,
        [product(context, f"p{i}", "مخزن ۵ لیتری", ("node-2",)) for i in range(5)],
        aliases=[alias(context, text="مخزن", category_id="node-3")],
    )
    rule = ProductTypeRule(rule_id="tanks", sources=("مخزن",), targets=("تجهیزات",))
    provider = PersianCategoryResolver([bundle], rules=(rule,))
    assert infer(bundle, "مخزن", provider).status == "ambiguous"
    answer = infer(bundle, "مخزن ۵لیتر", provider)
    assert [c.category_id for c in answer.candidates] == ["node-2"]


def test_joint_support_works_with_non_numeric_context_and_competing_head():
    context = named_catalog("جعبه بازی", "تجهیزات").snapshot
    bundle = build(
        context, [product(context, f"p{i}", "جعبه ابزار", ("node-2",)) for i in range(6)]
    )
    result = infer(bundle, "جعبه ابزار")
    assert [c.category_id for c in result.candidates] == ["node-2"]
    assert result.candidates[0].confidence.strength == "low"


def test_measured_terms_are_canonical_scoped_bounded_and_reloadable(tmp_path):
    context = named_catalog("چادر بازی کودک", "اقامت").snapshot
    items = [product(context, f"p{i}", "چادر چادر ۲نفره ۴ نفره", ("node-2",)) for i in range(3)]
    items += [product(context, "unassigned", "پتو ۲ نفره", ())]
    bundle = build(context, items)
    assert artifact_bytes(bundle.artifact) == artifact_bytes(
        build(context, reversed(items)).artifact
    )
    (row,) = bundle.artifact.measured_terms
    assert (row.category_id, row.term, row.unit, row.document_count) == (
        "node-2",
        "چادر",
        "نفره",
        3,
    )
    write_profile_bundle(tmp_path / "data", bundle)
    restored = load_profile_bundle(tmp_path / "data", bundle.snapshot.binding)
    assert infer(restored, "چادر ۴ نفره").candidates[0].category_id == "node-2"
    for change in [{"category_id": "foreign"}, {"unit": "unknown"}, {"document_count": 4}]:
        bad = json.loads(artifact_bytes(bundle.artifact))
        bad["measured_terms"][0].update(change)
        with pytest.raises(ProfileArtifactError):
            reload_changed(bundle, bad)
    with pytest.raises(ProfileBuildError):
        build(context, items, limits=ProfileBuildLimits(max_category_term_pairs=1))


@pytest.mark.parametrize("version", ["category-lexical-1", "category-lexical-2"])
def test_old_profiles_can_use_specific_standalone_unit_counts(version, tmp_path):
    bundle = make_bundle([(2, "چادر ۴ نفره", 6)], recipe=ProfileRecipe(version=version))
    assert "measured_terms" not in json.loads(artifact_bytes(bundle.artifact))
    write_profile_bundle(tmp_path / "old", bundle)
    loaded = load_profile_bundle(tmp_path / "old", bundle.snapshot.binding)
    assert select(loaded, ContextualFirst(q="چادر ۴نفره")).category_ids == ("node-2",)


def test_absent_synonym_target_does_not_veto_independent_measurement_evidence():
    bundle = make_bundle([(2, "مخزن ۵ لیتری", 4)])
    rule = ProductTypeRule(rule_id="tanks", sources=("مخزن",), targets=("آب رسانی",))
    provider = PersianCategoryResolver([bundle], rules=(rule,))
    assert infer(bundle, "مخزن", provider).status == "abstained"
    assert infer(bundle, "مخزن ۵لیتر", provider).candidates[0].category_id == "node-2"


def test_matching_partial_label_cannot_break_a_tie_between_two_supported_types():
    bundle = make_bundle([(1, "چادر بازی ۳نفره", 4), (2, "چادر ۳نفره", 4)])
    assert infer(bundle, "چادر ۳ نفره").status == "ambiguous"


def test_title_and_exact_label_support_together_win_over_title_evidence_alone():
    context = named_catalog("مخزن", "آب رسانی").snapshot
    bundle = build(
        context,
        [
            product(context, f"p{i}-{j}", "مخزن ۵ لیتری", (f"node-{i}",))
            for i in [1, 2]
            for j in range(4)
        ],
    )
    assert select(bundle, ContextualFirst(q="مخزن ۵لیتر")).category_ids == ("node-1",)
