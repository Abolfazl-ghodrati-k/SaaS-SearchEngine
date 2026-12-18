"""Step 4. Independently attested label parts and bounded Persian spacing recovery."""

import asyncio
import json

import pytest
from test_category_discovery import populated, variants
from test_category_lexical_resolver import infer, named_catalog
from test_category_profiles import alias, build, product
from test_category_ranking import generation, select
from test_category_resolver import claims
from test_persian_normalization import _artifact

from search_platform.category_intelligence.contracts import CategoryQuery, ResolverInput
from search_platform.category_intelligence.lexical_resolver import (
    LexicalResolverPolicy,
    PersianCategoryResolver,
)
from search_platform.category_intelligence.profiles import ProfileAttribute, ProfileRecipe
from search_platform.category_intelligence.ranking import (
    CategoryRankingService,
    apply_boost,
    replay_plan,
)
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.search.profile import compile_query


@pytest.fixture(scope="module")
def bags():
    return populated(
        ("پد و کیسه آب گرم", "خواب و استراحت"),
        variants(1, "کیسه آب گرم") + variants(2, "کیسه خواب"),
    )


@pytest.mark.parametrize(
    "text",
    [
        "کیسه ابگرم طبی",
        "کیسه آب گرم",
        "کیسه آب‌گرم",
        "کیسه‌آبگرم",
        "كيسه آبگرم طبی",
        "کیسهآبگرم",
    ],
)
def test_supported_part_preserves_the_original_query_and_filters(bags, text):
    result = infer(bags, text)
    assert result.status == "predicted"
    assert result.candidates[0].reasons == ("category_label", "category_profile")
    assert (
        result.input_sha256
        == ResolverInput(binding=bags.snapshot.binding, query=CategoryQuery(text=text)).input_sha256
    )
    plan = select(bags, ContextualFirst(q=text))
    assert plan.category_ids == ("node-1",)
    request = ProfileSearchRequest(
        q=text, filters=[{"field": "identifier", "operator": "equals", "value": "p1"}]
    )
    body, _, _ = compile_query(_artifact(rich=True), request, "tenant-a")
    original = body["query"]["bool"]
    before = json.dumps(body)
    ranked = apply_boost(body, plan)
    assert json.dumps(body) == before
    inner = ranked["query"]["bool"]["must"][0]["function_score"]["query"]["script_score"]["query"][
        "bool"
    ]
    if text in ("کیسه‌آبگرم", "کیسهآبگرم"):
        assert plan.title_spelling == "کیسه اب گرم"
        branch = inner["should"].pop()["bool"]
        assert branch["filter"] == [{"terms": {"category_ids": ["node-1"]}}]
        assert branch["must"] == [{"match_phrase": {"title": {"query": "کیسه اب گرم", "slop": 0}}}]
    else:
        assert plan.title_spelling is None
    assert inner == original


def test_full_label_and_another_supported_product_type_survive(bags):
    assert infer(bags, "پد و کیسه آب گرم").candidates[0].confidence.strength == "high"
    assert select(bags, ContextualFirst(q="کیسه خواب")).category_ids == ("node-2",)
    assert infer(bags, "کیسه ابگرم", protected_identifier=True).reason == "protected_identifier"
    assert (
        infer(bags, "کیسه ابگرم", explicit_category_ids=("node-2",)).reason == "explicit_category"
    )


@pytest.mark.parametrize(
    "text",
    [
        "کیسه",
        "کیسه آب",
        "آب گرم",
        "پد",
        "کیسه زباله",
        "کیسه ابگرم ناشناخته",
        "کیسه و ابگرم",
        "کیسه AB-32 ابگرم",
        "بدون کیسه ابگرم",
        "کیسه ابگرم قاب",
    ],
)
def test_fragments_missing_context_and_unrelated_qualifiers_never_get_priority(bags, text):
    assert select(bags, ContextualFirst(q=text)) is None


@pytest.mark.parametrize("separator", ["، ", ", ", " و ", "‌و‌"])
def test_both_sides_need_their_own_title_evidence(separator):
    label = "پاکت هدیه" + separator + "ساک خرید"
    bundle = populated((label,), variants(1, "پاکت هدیه") + variants(1, "ساک خرید"))
    for query in ("پاکتهدیه", "پاکت هدیه", "ساک خرید", "ساکخرید"):
        assert select(bundle, ContextualFirst(q=query)).category_ids == ("node-1",)
    sparse = populated((label,), variants(1, "پاکت هدیه") + variants(1, "ساک خرید", 2))
    assert select(sparse, ContextualFirst(q="ساکخرید")) is None
    assert select(sparse, ContextualFirst(q="پاکتهدیه")).category_ids == ("node-1",)


def test_several_separators_and_an_already_joined_label():
    bundle = populated(
        ("جاشمعی، جاعودی و آباژور",),
        variants(1, "جا شمعی") + variants(1, "جاعودی") + variants(1, "آباژور"),
    )
    for text in ("جاشمعی", "جا شمعی", "جا‌عودی", "آباژور", "جاشمعی، جاعودی و آباژور"):
        assert select(bundle, ContextualFirst(q=text)).category_ids == ("node-1",)


def test_only_independent_occurrences_count_for_fixed_expressions():
    fixed = variants(1, "پیچ و مهره", 15)
    for extra in ([], variants(1, "پیچ کوچک", 2)):
        bundle = populated(("پیچ و مهره",), fixed + extra)
        for word in ("پیچ", "مهره"):
            assert select(bundle, ContextualFirst(q=word)) is None
        assert select(bundle, ContextualFirst(q="پیچ و مهره")).category_ids == ("node-1",)
    independent = populated(("پیچ و مهره",), fixed + variants(1, "پیچ کوچک", 3))
    assert select(independent, ContextualFirst(q="پیچ")).category_ids == ("node-1",)


def test_attributes_or_later_mentions_do_not_validate_an_independent_product():
    ctx = named_catalog("عنبر و عطرساز").snapshot
    items = [
        product(
            ctx,
            f"p{i}",
            f"نمونه عنبر {i}",
            ("node-1",),
            attributes=(ProfileAttribute(key="material", values=("عطرساز",)),),
        )
        for i in range(10)
    ]
    bundle = build(ctx, items)
    for query in ("عنبر", "عطرساز", "عطر ساز"):
        assert select(bundle, ContextualFirst(q=query)) is None


def test_complete_literal_and_reviewed_alias_win_over_inferred_spacing():
    ctx = named_catalog("ابزار و نور سنج", "نورسنج", "تجهیزات").snapshot
    items = [product(ctx, f"p{i}", f"نور سنج مدل {i}", ("node-1",)) for i in range(4)]
    bundle = build(ctx, items, aliases=[alias(ctx, category_id="node-3", text="نور سنج")])
    assert infer(bundle, "نورسنج").candidates[0].category_id == "node-2"
    assert infer(bundle, "نور سنج").candidates[0].category_id == "node-3"
    assert infer(bundle, "نور سنج").candidates[0].reasons == ("reviewed_alias",)


def test_same_spelling_keeps_all_candidates_and_context_breaks_ties():
    bundle = populated(
        ("هدایا و کتاب کاردان", "چاپ، کتابکار دان"),
        variants(1, "کتاب کاردان") + variants(2, "کتابکار دان دانشجو"),
    )
    result = infer(bundle, "کتابکاردان")
    assert result.status == "ambiguous"
    assert {c.category_id for c in result.candidates} == {"node-1", "node-2"}
    assert select(bundle, ContextualFirst(q="کتابکاردان دانشجو")).category_ids == ("node-2",)
    assert select(bundle, ContextualFirst(q="کتاب کاردان")).category_ids == ("node-1",)


def test_title_support_never_crosses_tenant_or_category_boundaries():
    labels = ("پد و کیسه آب گرم", "گردش")
    first = populated(labels, variants(1, "کیسه آب گرم"))
    second = populated(labels, variants(2, "کیسه آب گرم"), tenant="tenant-b")
    resolver = PersianCategoryResolver([first, second])
    assert infer(first, "کیسه ابگرم", resolver).candidates[0].category_id == "node-1"
    assert all(c.category_id != "node-1" for c in infer(second, "کیسه ابگرم", resolver).candidates)
    for bundle in (
        named_catalog(*labels),
        populated(
            labels, variants(1, "کیسه آب گرم"), recipe=ProfileRecipe(version="category-lexical-3")
        ),
    ):
        assert select(bundle, ContextualFirst(q="کیسه ابگرم")) is None
        assert select(bundle, ContextualFirst(q="پد و کیسه آب گرم")).category_ids == ("node-1",)


def test_title_and_query_limits_fail_closed(bags):
    with pytest.raises(ValueError, match="entry budget"):
        PersianCategoryResolver([bags], policy=LexicalResolverPolicy(max_index_entries=1))
    provider = PersianCategoryResolver([bags], policy=LexicalResolverPolicy(max_query_tokens=1))
    assert infer(bags, "کیسه ابگرم", provider).reason == "insufficient_evidence"
    ambiguous = populated(
        ("پد و کیسه آب گرم", "گرمایش و کیسه آب گرم"),
        variants(1, "کیسه آب گرم") + variants(2, "کیسه آب گرم"),
    )
    provider = PersianCategoryResolver(
        [ambiguous], policy=LexicalResolverPolicy(max_candidate_visits=1)
    )
    assert infer(ambiguous, "کیسه ابگرم", provider).reason == "insufficient_evidence"


def test_joined_title_phrase_can_identify_a_branch_with_an_unrelated_label():
    bundle = populated(("سفر", "صنایع دستی"), variants(1, "چوب ماهیگیری") + variants(2, "چوب گردو"))
    plan = select(bundle, ContextualFirst(q="چوبماهیگیری"))
    assert plan.category_ids == ("node-1",)
    assert plan.title_spelling == "چوب ماهیگیری"
    assert select(bundle, ContextualFirst(q="چوبماهیگیری ناشناخته")) is None
    assert select(bundle, ContextualFirst(q="چوبماهیگیری گردو")) is None


def test_compact_collisions_in_different_tenants_are_kept_separate():
    first = populated(("تجهیزات و تراز برق", "ابزار"), variants(1, "تراز برق"))
    second = populated(("ابزار", "سنجش و تراز برق"), variants(2, "تراز برق"), tenant="tenant-b")
    resolver = PersianCategoryResolver([first, second])
    for catalog, target in [(first, "node-1"), (second, "node-2")]:
        result = infer(catalog, "ترازبرق", resolver)
        assert [x.category_id for x in result.candidates] == [target]


def test_joined_brand_collision_preserves_the_complete_validated_type():
    ctx = named_catalog("اندازه گیری و نور سنج", "نوشت افزار").snapshot
    items = [product(ctx, f"meter{i}", f"نور سنج ابزار مدل {i}", ("node-1",)) for i in range(5)]
    items.append(
        product(
            ctx,
            "brand",
            "نوشت افزار",
            ("node-2",),
            attributes=(ProfileAttribute(key="brand", values=("نورسنج",)),),
        )
    )
    result = infer(build(ctx, items), "نورسنج")
    assert result.candidates[0].category_id == "node-1"
    assert "brand" not in result.candidates[0].reasons


def test_reviewed_translation_requires_a_supported_component():
    supported = populated(("آینه و ریمل",), variants(1, "ریمل مشکی"))
    assert select(supported, ContextualFirst(q="mascara")).category_ids == ("node-1",)
    unsupported = populated(("آینه و ریمل",), variants(1, "آینه ساده"))
    assert select(unsupported, ContextualFirst(q="mascara")) is None


def test_spelling_replay_requires_the_original_letters_and_analyzed_title(bags):
    request = ContextualFirst(q="كيسهآبگرم")
    plan = select(bags, request)
    assert plan.schema_version == "category-priority-3"
    raw = plan.model_dump(mode="json")
    artifact = _artifact(rich=True)
    assert replay_plan(raw, claims(), generation(bags), artifact, request) == plan
    for changes in (
        {"title_spelling": "کیسه خواب"},
        {"title_spelling": "کیسهابگرم"},
        {"title_spelling": "کیسه  اب گرم"},
        {"title_spelling": None},
        {"schema_version": "category-priority-1"},
        {"modifier": "نارنجی"},
    ):
        with pytest.raises(ValueError):
            replay_plan(raw | changes, claims(), generation(bags), artifact, request)
    artifact.search_contract.fields[:] = [
        f for f in artifact.search_contract.fields if f.path != "title"
    ]
    with pytest.raises(ValueError):
        replay_plan(raw, claims(), generation(bags), artifact, request)


def test_one_attested_form_per_tenant_and_no_broadening_for_a_label_alone():
    first = populated(("نور سنج",), variants(1, "نور سنج"))
    second = populated(("نور سنج",), variants(1, "نورسنج"), tenant="tenant-b")
    resolver = PersianCategoryResolver([first, second])
    for bundle, joined, spaced in ((first, "نور سنج", None), (second, None, "نورسنج")):
        binding = bundle.snapshot.binding
        assert resolver.title_spelling(binding, "نورسنج", "node-1") == joined
        assert resolver.title_spelling(binding, "نور سنج", "node-1") == spaced
        for q in ("نورسنج مدل", "نورسنج A50", "نور و سنج", "نور-سنج", "بدون نورسنج"):
            assert resolver.title_spelling(binding, q, "node-1") is None
    for bundle in (named_catalog("نور سنج"), populated(("نور سنج",), variants(1, "نور سنج", 2))):
        assert select(bundle, ContextualFirst(q="نورسنج")).title_spelling is None


def test_competing_title_boundaries_do_not_choose_a_spelling_arbitrarily():
    bundle = populated(("کتاب کاردان",), variants(1, "کتاب کاردان") + variants(1, "کتابکار دان"))
    assert select(bundle, ContextualFirst(q="کتابکاردان")).title_spelling is None


def test_spacing_is_opted_out_for_unsearchable_titles_and_other_tenants(bags):
    async def verify():
        service = CategoryRankingService([bags])
        try:
            request = ContextualFirst(q="کیسهآبگرم")
            plan = await service.resolve(claims(), generation(bags), request, searches_title=False)
            assert plan.schema_version == "category-priority-1"
            assert plan.title_spelling is None
            assert await service.resolve(claims("other"), generation(bags), request) is None
            other_source = claims().model_copy(update={"source_id": "other"})
            assert await service.resolve(other_source, generation(bags), request) is None
        finally:
            assert await service.aclose()

    asyncio.run(verify())
