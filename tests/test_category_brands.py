"""Tenant-wide brand evidence must not change the customer's retrieval query."""

import json
from uuid import uuid4

import pytest
from test_category_lexical_resolver import infer
from test_category_profiles import build, product, reload_changed
from test_category_ranking import select
from test_category_resolver import snapshot

from search_platform.category_intelligence.contracts import CategoryNode
from search_platform.category_intelligence.lexical_resolver import PersianCategoryResolver
from search_platform.category_intelligence.profile_store import (
    load_profile_bundle,
    write_profile_bundle,
)
from search_platform.category_intelligence.profiles import (
    ProfileArtifactError,
    ProfileAttribute,
    ProfileBuildError,
    ProfileBuildLimits,
    ProfileRecipe,
    artifact_bytes,
)
from search_platform.category_intelligence.ranking import apply_boost
from search_platform.contracts.contextual_facets import ContextualFirst


def context_for(tenant="tenant-a", *, include_piano=True):
    return snapshot(
        tenant,
        nodes=[
            CategoryNode(
                category_id=identifier,
                label=label,
                parent_id=None,
                source_id="source",
                taxonomy_id="catalog",
                incarnation=uuid4(),
                head_revision=1,
            )
            for identifier, label in [
                ("mascara", "ریمل"),
                ("shampoo", "شامپو"),
                ("piano", "پیانو"),
                ("phone", "گوشی موبایل"),
                ("case", "قاب گوشی"),
                ("instrument", "گیتار"),
                ("shoe", "کفش"),
                ("hair_dye", "رنگ مو"),
            ]
            if include_piano or identifier != "piano"
        ],
    )


def branded(context, *brands):
    return product(
        context,
        "brand-source",
        title="نمونه",
        categories=("shampoo",),
        attributes=(ProfileAttribute(key="brand", values=brands),),
    )


@pytest.fixture()
def bundle():
    context = context_for()
    return build(
        context,
        [
            branded(
                context,
                "مای",
                "مای بیبی",
                "گلدن رز",
                "Oral-B",
                "361 درجه",
                "پیانو",
                "مو",
                "متفرقه",
                "یاماها",
            )
        ],
    )


@pytest.mark.parametrize(
    "query",
    [
        "ریمل مای",
        "مای ریمل",
        "ریمل مَاي",
        "ریمل ماى",
        "ریمل مای بیبی",
        "ریمل گلدن رز",
        "گلدن‌رز ریمل",
        "ریمل ORAL B",
        "ریمل 361 درجه",
        "ریمل ۳۶۱ درجه",
        "ریمل برند مای",
        "مارک گلدن رز ریمل",
        "ریمل مشکی مای",
    ],
)
def test_full_brand_is_optional_even_when_absent_from_category(bundle, query):
    result = infer(bundle, query)
    assert result.status == "predicted"
    assert result.candidates[0].category_id == "mascara"
    assert "brand" in result.candidates[0].reasons
    assert "category_profile" not in result.candidates[0].reasons


@pytest.mark.parametrize(
    "query",
    [
        "مای",
        "مای بیبی",
        "مای قرمز",
        "گلدن رز",
        "ریمل گلدن",
        "ریمل رز",
        "ریمل درجه",
        "ریمل برند ناشناخته",
        "ریمل متفرقه",
        "ریمل مای ناشناخته",
        "ریمل بدون مای",
        "ریمل پیانو",
    ],
)
def test_brand_alone_partial_name_unknown_context_and_competing_types_never_force_priority(
    bundle, query
):
    assert select(bundle, ContextualFirst(q=query)) is None


@pytest.mark.parametrize("query", ["پیانو", "پیانو مشکی", "پيانو", "برند پیانو"])
def test_category_wins_over_identically_named_brand(bundle, query):
    result = infer(bundle, query)
    assert result.status == "predicted"
    assert result.candidates[0].category_id == "piano"
    assert result.candidates[0].reasons == ("category_label",)
    assert select(bundle, ContextualFirst(q=query)).category_ids == ("piano",)


def test_category_precedence_is_per_complete_name_and_per_tenant():
    context = context_for()
    first = build(context, [branded(context, "رنگ مو", "پیانو", "مای", "گیتار نو")])
    other = context_for("other", include_piano=False)
    second = build(other, [branded(other, "پیانو")])
    provider = PersianCategoryResolver([first, second])
    assert infer(first, "رنگ مو", provider).candidates[0].reasons == ("category_label",)
    result = infer(first, "پیانو مای", provider)
    assert result.candidates[0].category_id == "piano"
    assert "brand" in result.candidates[0].reasons
    assert infer(first, "گیتار نو", provider).status == "abstained"
    assert infer(first, "پیانو", provider).candidates[0].category_id == "piano"
    assert infer(second, "پیانو", provider).status == "abstained"
    assert infer(second, "ریمل پیانو", provider).candidates[0].category_id == "mascara"


def test_product_phrases_and_bypasses_survive_brand_detection(bundle):
    for query, category in [
        ("ریمل مشکی", "mascara"),
        ("رنگ مو", "hair_dye"),
        ("قاب گوشی مای", "case"),
        ("گیتار یاماها", "instrument"),
    ]:
        assert select(bundle, ContextualFirst(q=query)).category_ids == (category,)
    assert infer(bundle, "ریمل مای", protected_identifier=True).reason == "protected_identifier"
    assert (
        infer(bundle, "ریمل مای", explicit_category_ids=("shampoo",)).reason == "explicit_category"
    )


def test_original_brand_remains_in_lexical_scoring_without_a_filter(bundle):
    request = ContextualFirst(q="ریمل مای")
    plan = select(bundle, request)
    query = {"match": {"title": request.q}}
    boosted = apply_boost({"query": query}, plan)
    fn = boosted["query"]["bool"]["must"][0]["function_score"]
    assert fn["query"]["script_score"]["query"] == {"match": {"title": "ریمل مای"}}
    assert fn["functions"][0]["filter"] == {"terms": {"category_ids": ["mascara"]}}


def test_brand_dictionary_is_bound_to_exact_bundle_and_survives_reload(bundle, tmp_path):
    other = context_for("tenant-b")
    second = build(other, [branded(other, "دیگر")])
    write_profile_bundle(tmp_path / "bundle", bundle)
    restored = load_profile_bundle(tmp_path / "bundle", bundle.snapshot.binding)
    provider = PersianCategoryResolver([restored, second])
    assert infer(restored, "ریمل مای", provider).status == "predicted"
    assert infer(second, "ریمل مای", provider).status == "abstained"
    assert infer(second, "ریمل دیگر", provider).status == "predicted"
    assert infer(restored, "ریمل دیگر", provider).status == "abstained"


def test_dictionary_is_deterministic_bounded_and_excludes_title_only_names():
    context = context_for()
    unassigned = product(
        context,
        "unassigned",
        title="نام ساختگی",
        categories=(),
        attributes=(ProfileAttribute(key="brand", values=("سرو",)),),
    )
    a = build(context, [branded(context, "مای", "گلدن رز", "مای"), unassigned])
    b = build(context, [unassigned, branded(context, "گلدن رز", "مای")])
    assert artifact_bytes(a.artifact) == artifact_bytes(b.artifact)
    assert set(a.artifact.brands) == {"مای", "گلدن رز", "سرو"}
    with pytest.raises(ProfileBuildError, match="Brand dictionary budget"):
        build(
            context, [branded(context, "مای", "گلدن رز")], limits=ProfileBuildLimits(max_brands=1)
        )
    damaged = json.loads(artifact_bytes(a.artifact))
    damaged["brands"].append("مای")
    with pytest.raises(ProfileArtifactError):
        reload_changed(a, damaged)


def test_old_profile_keeps_canonical_bytes_and_prior_decisions(tmp_path):
    context = context_for()
    items = [branded(context, "مای")]
    old = build(context, items, recipe=ProfileRecipe(version="category-lexical-1"))
    new = build(context, items)
    assert "brands" not in json.loads(artifact_bytes(old.artifact))
    assert old.artifact.profiles == new.artifact.profiles
    assert old.snapshot.binding != new.snapshot.binding
    write_profile_bundle(tmp_path / "old", old)
    restored = load_profile_bundle(tmp_path / "old", old.snapshot.binding)
    assert infer(restored, "ریمل مای").status == "abstained"
    assert infer(new, "ریمل مای").status == "predicted"
