"""Shared language, tenant-local category interpretation and conservative decisions."""

import asyncio
from uuid import UUID, uuid4

import pytest
from test_category_profiles import alias, build, product
from test_category_resolver import claims, snapshot

from search_platform.category_intelligence.contracts import (
    CategoryNode,
    CategoryQuery,
    ResolverInput,
)
from search_platform.category_intelligence.lexical_resolver import (
    LexicalResolverPolicy,
    PersianCategoryResolver,
    category_tokens,
)
from search_platform.category_intelligence.profiles import ProfileArtifactError
from search_platform.category_intelligence.resolver import CategoryResolverRunner
from search_platform.category_intelligence.vocabulary import ProductTypeRule


def catalog(tenant="tenant-a", variant=False, genders=False, products=()):
    entries = (
        [
            ("clothes", "پوشاک", None),
            ("sport", "کفش ورزشی", "clothes"),
        ]
        if variant
        else [
            ("shoes", "کفش", None),
            ("sneakers", "کتانی", "shoes"),
            ("pens", "قلم", None),
            ("stylus", "قلم لمسی", None),
            ("phone", "گوشی موبایل", None),
            ("case", "کاور گوشی", None),
            ("coffee", "قهوه", None),
        ]
    )
    if genders:
        entries += [("male", "کتانی مردانه", "sneakers"), ("female", "کتانی زنانه", "sneakers")]
    nodes = [
        CategoryNode(
            category_id=i,
            label=label,
            parent_id=parent,
            source_id="source",
            taxonomy_id="catalog",
            incarnation=UUID(int=n),
            head_revision=1,
        )
        for n, (i, label, parent) in enumerate(entries, 1)
    ]
    context = snapshot(tenant, nodes=nodes)
    return build(context, products)


def infer(bundle, text, provider=None, **query_options):
    provider = provider or PersianCategoryResolver([bundle])
    query = CategoryQuery(text=text, **query_options)

    async def exercise():
        runner = CategoryResolverRunner(provider)
        try:
            return await runner.resolve(
                claims(bundle.snapshot.taxonomy.tenant_id),
                query,
                bundle.snapshot.binding,
                bundle.snapshot,
            )
        finally:
            assert await runner.aclose()

    return asyncio.run(exercise())


@pytest.mark.parametrize(
    "text,expected",
    [
        ("کفش", "shoes"),
        ("كفش سیاه", "shoes"),
        ("کتونی کوچیک", "sneakers"),
        ("sneakers", "sneakers"),
        ("کفش کتانی", "sneakers"),
        ("قاب گوشی", "case"),
        ("قهوه", "coffee"),
        ("کتونی رنگ قرمز", "sneakers"),
        ("کتونی قهوه ای", "sneakers"),
    ],
)
def test_native_and_shared_language_predict_supported_local_categories(text, expected):
    bundle = catalog()
    result = infer(bundle, text)
    assert result.status == "predicted"
    assert [c.category_id for c in result.candidates] == [expected]
    assert result.candidates[0].confidence.kind == "heuristic"
    assert (
        result.input_sha256
        == ResolverInput(
            binding=bundle.snapshot.binding, query=CategoryQuery(text=text)
        ).input_sha256
    )


def test_one_engine_handles_differently_structured_tenant_catalogs_and_cold_starts():
    first, second = catalog(), catalog("tenant-b", variant=True)
    provider = PersianCategoryResolver([first, second])
    assert infer(first, "کتونی", provider).candidates[0].category_id == "sneakers"
    assert infer(second, "کتونی", provider).candidates[0].category_id == "sport"
    assert provider.manifest == PersianCategoryResolver([second, first]).manifest
    assert second.artifact.products == 0


@pytest.mark.parametrize(
    "text", ["قرمز", "کوچیک", "مردانه", "ززژ ۱۲ ؟؟", "DKP-123/AB", "ناموجود ایکس زد کیو"]
)
def test_noise_modifiers_and_identifiers_do_not_become_category_guesses(text):
    result = infer(catalog(), text)
    assert result.status == "abstained" and not result.candidates


def test_ambiguous_names_stay_ambiguous_and_unknown_context_abstains():
    bundle = catalog()
    result = infer(bundle, "قلم قرمز")
    assert result.status == "ambiguous"
    assert {c.category_id for c in result.candidates} == {"pens", "stylus"}
    assert infer(bundle, "کفش ززژ").reason == "insufficient_evidence"
    assert infer(bundle, "کفش نه کتانی").reason == "insufficient_evidence"


def test_explicit_intents_bypass_inference_and_original_queries_are_unchanged():
    bundle = catalog()
    text = "  کتونی AB-۱۲3  "
    result = infer(bundle, text, protected_identifier=True)
    assert result.reason == "protected_identifier" and result.attempts == ()
    result = infer(bundle, text, explicit_category_ids=("pens",))
    assert result.reason == "explicit_category" and not result.candidates
    assert category_tokens(text) == ("کتونی",)
    assert text == "  کتونی AB-۱۲3  "


def test_gender_refines_supported_children_without_interpreting_small_as_child_age():
    bundle = catalog(genders=True)
    assert infer(bundle, "کتونی مردونه").candidates[0].category_id == "male"
    assert infer(bundle, "کتونی زنونه").candidates[0].category_id == "female"
    assert infer(bundle, "کتونی کوچیک").candidates[0].category_id == "sneakers"


def test_parent_fallback_is_supported_low_confidence_and_never_arbitrary_department():
    base = snapshot(
        nodes=[
            CategoryNode(
                category_id="shoes",
                label="کفش",
                parent_id=None,
                source_id="source",
                taxonomy_id="catalog",
                incarnation=uuid4(),
                head_revision=1,
            )
        ]
    )
    bundle = build(base)
    answer = infer(bundle, "کتونی")
    assert answer.candidates[0].category_id == "shoes"
    assert answer.candidates[0].confidence.strength == "low"
    assert "parent_fallback" in answer.candidates[0].reasons
    department = catalog(variant=True)
    assert infer(department, "گوشی").status == "abstained"


def test_out_of_catalog_compound_types_do_not_fall_back_to_embedded_device_words():
    context = snapshot(
        nodes=[
            CategoryNode(
                category_id="phone",
                label="گوشی موبایل",
                source_id="source",
                taxonomy_id="catalog",
                incarnation=uuid4(),
                head_revision=1,
            )
        ]
    )
    bundle = build(context)
    assert infer(bundle, "گوشی").status == "predicted"
    assert infer(bundle, "قاب گوشی").status == "abstained"
    assert infer(bundle, "باتری گوشی").status == "abstained"


def test_reviewed_category_aliases_work_without_retraining_or_extra_products():
    context = snapshot()
    bundle = build(context, aliases=[alias(context, text="کفش راحتی")])
    result = infer(bundle, "کفش راحتی")
    assert result.candidates[0].category_id == "sneakers"
    assert "reviewed_alias" in result.candidates[0].reasons


def test_product_evidence_can_explain_context_but_a_brand_alone_is_not_a_type():
    context = snapshot()
    items = [
        product(context, f"p{i}", title="کفش راحتی برندنو", categories=("sneakers",))
        for i in range(5)
    ]
    bundle = build(context, items)
    result = infer(bundle, "کتونی برندنو")
    assert result.status == "predicted"
    assert "category_profile" in result.candidates[0].reasons
    assert infer(bundle, "برندنو").status == "abstained"


def test_two_discriminative_product_terms_can_provide_low_confidence_evidence():
    context = snapshot()
    bundle = build(
        context,
        [product(context, f"p{i}", title="جوهر روان", categories=("pens",)) for i in range(4)],
    )
    result = infer(bundle, "جوهر روان")
    assert result.status == "predicted"
    assert result.candidates[0].category_id == "pens"
    assert result.candidates[0].confidence.strength == "low"
    assert infer(bundle, "جوهر روان ززژ").status == "abstained"


def test_incompatible_product_type_units_remain_ambiguous():
    result = infer(catalog(), "کفش و قلم")
    assert result.status == "ambiguous"
    assert {c.category_id for c in result.candidates} == {"shoes", "pens", "stylus"}


def test_more_than_three_tied_meanings_abstain_without_hiding_alternatives():
    nodes = [
        CategoryNode(
            category_id=f"c{i}",
            label="قلم",
            source_id="source",
            taxonomy_id="catalog",
            incarnation=uuid4(),
            head_revision=1,
        )
        for i in range(4)
    ]
    result = infer(build(snapshot(nodes=nodes)), "قلم")
    assert result.status == "abstained" and result.reason == "insufficient_evidence"


def test_unregistered_or_stale_profile_bindings_never_return_foreign_categories():
    first, second = catalog(), catalog("other", variant=True)
    provider = PersianCategoryResolver([first])

    async def direct():
        with pytest.raises(ProfileArtifactError):
            await provider.resolve(
                ResolverInput(binding=second.snapshot.binding, query=CategoryQuery(text="کتونی")),
                second.snapshot,
            )

    asyncio.run(direct())
    result = infer(second, "کتونی", provider)
    assert result.reason == "unavailable" and not result.candidates


def test_query_and_index_budgets_abstain_or_fail_without_partial_predictions():
    bundle = catalog()
    provider = PersianCategoryResolver([bundle], policy=LexicalResolverPolicy(max_query_tokens=1))
    assert infer(bundle, "کتونی قرمز", provider).reason == "insufficient_evidence"
    provider = PersianCategoryResolver(
        [bundle], policy=LexicalResolverPolicy(max_candidate_visits=1)
    )
    assert infer(bundle, "کتونی", provider).status == "predicted"
    assert infer(bundle, "قلم", provider).reason == "insufficient_evidence"
    with pytest.raises(ValueError, match="entry budget"):
        PersianCategoryResolver([bundle], policy=LexicalResolverPolicy(max_index_entries=1))
    with pytest.raises(ValueError, match="Duplicate"):
        PersianCategoryResolver([bundle, bundle])


def test_vocabulary_and_policy_changes_are_versioned_and_do_not_create_category_ids():
    bundle = catalog()
    provider = PersianCategoryResolver([bundle])
    rule = ProductTypeRule(
        rule_id="unavailable-type", sources=("ناشناخته",), targets=("دسته ساختگی",)
    )
    changed = PersianCategoryResolver([bundle], rules=(rule,))
    assert provider.manifest.identity != changed.manifest.identity
    assert infer(bundle, "ناشناخته", changed).status == "abstained"
    with pytest.raises(AttributeError):
        provider.policy = LexicalResolverPolicy()
    with pytest.raises(ValueError, match="unique"):
        PersianCategoryResolver([bundle], rules=(rule, rule))


def test_predictions_are_deterministic_and_use_only_heuristic_confidence():
    bundle = catalog(genders=True)
    provider = PersianCategoryResolver([bundle])
    first = infer(bundle, "کتونی زنونه", provider)
    second = infer(bundle, "کتونی زنونه", provider)
    assert first == second
    assert provider.manifest.identity.calibration_version is None
    assert all(c.confidence.kind == "heuristic" for c in first.candidates)


def test_computer_mouse_spelling_does_not_expand_to_hair_mousse():
    nodes = [
        CategoryNode(
            category_id="hair",
            label="موس مو",
            source_id="source",
            taxonomy_id="catalog",
            incarnation=uuid4(),
            head_revision=1,
        )
    ]
    bundle = build(snapshot(nodes=nodes))
    assert infer(bundle, "ماوس").status == "abstained"
    nodes.append(
        CategoryNode(
            category_id="mouse",
            label="ماوس",
            source_id="source",
            taxonomy_id="catalog",
            incarnation=uuid4(),
            head_revision=1,
        )
    )
    bundle = build(snapshot(nodes=nodes))
    assert infer(bundle, "ماوس").candidates[0].category_id == "mouse"
    assert infer(bundle, "موس").status == "ambiguous"


@pytest.mark.parametrize("noun", ["کفش", "شامپو"])
def test_related_taxonomy_variants_form_one_type_intent_without_a_synthetic_category(noun):
    nodes = [
        CategoryNode(
            category_id=f"variant-{i}",
            label=f"{noun} {suffix}",
            source_id="source",
            taxonomy_id="catalog",
            incarnation=uuid4(),
            head_revision=1,
        )
        for i, suffix in enumerate(("مردانه", "زنانه", "دخترانه", "پسرانه", "نوزاد"))
    ]
    bundle = build(snapshot(nodes=nodes))
    for modifier in ("", " قرمز", " مشکی", " کوچیک"):
        result = infer(bundle, noun + modifier)
        assert result.status == "predicted" and result.schema_version == "1.1"
        assert not result.candidates and result.family.label == noun
        assert {c.category_id for c in result.family.members} == {n.category_id for n in nodes}
        assert all(c.path == (c.category_id,) for c in result.family.members)
        assert infer(bundle, "قرمز").status == "abstained"


def test_variant_families_never_hide_unknown_context_or_incompatible_types():
    bundle = catalog()
    assert infer(bundle, "کفش ززژ").status == "abstained"
    result = infer(bundle, "کفش قلم")
    assert result.status == "ambiguous" and result.family is None


def test_family_member_limit_abstains_instead_of_truncating_the_intent():
    nodes = [
        CategoryNode(
            category_id=f"c{i}",
            label=f"کفش نوع{chr(0x0627 + i)}",
            source_id="source",
            taxonomy_id="catalog",
            incarnation=uuid4(),
            head_revision=1,
        )
        for i in range(17)
    ]
    assert infer(build(snapshot(nodes=nodes)), "کفش قرمز").reason == "insufficient_evidence"


def named_catalog(*labels):
    return build(
        snapshot(
            nodes=[
                CategoryNode(
                    category_id=f"node-{i}",
                    label=label,
                    parent_id=None,
                    source_id="source",
                    taxonomy_id="catalog",
                    incarnation=UUID(int=i),
                    head_revision=1,
                )
                for i, label in enumerate(labels, 1)
            ]
        )
    )


@pytest.mark.parametrize(
    "text,label",
    [
        ("مدادابرو مشکی", "مداد ابرو"),
        ("کرم دورچشم", "کرم دور چشم"),
        ("تی‌شرت نخی زنونه", "تی شرت زنانه"),
        ("تیشرت پسرونه سایز XL", "تی شرت پسرانه"),
        ("ادکلون زنونه", "عطر و ادکلن زنانه"),
        ("ساعت مچی عقربه ای مردانه ضد آب", "ساعت مردانه"),
        ("ناخن‌گیر استیل", "ناخن گیر"),
        ("روسری خردلی", "شال و روسری زنانه"),
        ("سشووار حرفه‌ای", "سشوار"),
        ("مصواک نرم", "مسواک"),
        ("کفش مجلسی زنانه", "کفش زنانه"),
    ],
)
def test_type_inference_with_recoverable_spelling_and_modifiers(text, label):
    bundle = named_catalog(label)
    result = infer(bundle, text)
    assert result.status == "predicted"
    assert result.candidates[0].category_id == "node-1"
    assert (
        result.input_sha256
        == ResolverInput(
            binding=bundle.snapshot.binding, query=CategoryQuery(text=text)
        ).input_sha256
    )


def test_joined_literals_collisions_and_reviewed_aliases():
    ambiguous = named_catalog("کتاب کاردان", "کتابکار دان")
    # Two distinct legitimate segmentations of a joined local expression.
    assert infer(ambiguous, "کتابکاردان").status == "ambiguous"
    literal = named_catalog("مداد ابرو", "مدادابرو")
    assert infer(literal, "مدادابرو").candidates[0].category_id == "node-2"
    context = snapshot()
    bundle = build(context, aliases=[alias(context, text="کفش پارچه")])
    result = infer(bundle, "کفشپارچه")
    assert result.candidates[0].reasons == ("reviewed_alias",)
    assert result.candidates[0].confidence.strength == "medium"


def test_recovery_never_hides_a_literal_other_type_or_unknown_context():
    bundle = named_catalog(
        "سشوار", "مصواک", "مسواک", "قلم", "قلم لمسی", "کفش", "کیف", "ساعت مردانه"
    )
    assert infer(bundle, "مصواک").candidates[0].category_id == "node-2"
    for text in (
        "سشوووار",
        "بدون سشووار",
        "سشووار ناشناخته",
        "قلم نخی",
        "سشووار کیف",
        "کفش ناشناخته نخی",
        "بند ساعت مچی مردانه",
    ):
        assert infer(bundle, text).status != "predicted"


@pytest.mark.parametrize(
    "text",
    ["نخی", "ضد آب", "خردلی", "سرمه ای", "XL", "حرفه ای", "استیل", "نخی مردونه", "زنونه نخی"],
)
def test_modifiers_without_types_stay_unranked(text):
    assert infer(catalog(), text).status == "abstained"


def test_shared_types_and_genuine_ambiguity():
    bundle = named_catalog(
        "رژ لب مایع", "رژ لب جامد", "پالت رنگ", "سایه چشم", "ساق مردانه", "جوراب و ساق زنانه"
    )
    family = infer(bundle, "رژلب مات").family
    assert {m.category_id for m in family.members} == {"node-1", "node-2"}
    for query in ("پالت", "ساق"):
        assert infer(bundle, query).status == "ambiguous"


def test_noun_support_requires_local_direct_title_evidence_and_specificity():
    context = snapshot()

    def populated(title, n=12, other=0):
        return build(
            context,
            [product(context, f"n{i}", title=title) for i in range(n)]
            + [product(context, f"a{i}", title=title, categories=("pens",)) for i in range(other)],
        )

    rich = populated("مانتو برندنو")
    cold = catalog("tenant-b", variant=True)
    provider = PersianCategoryResolver([rich, cold])
    result = infer(rich, "مانتو مشکی", provider)
    assert result.status == "predicted"
    assert result.candidates[0].reasons == ("category_profile",)
    assert result.candidates[0].confidence.strength == "medium"
    assert infer(cold, "مانتو مشکی", provider).status == "abstained"
    assert infer(rich, "برندنو", provider).status == "abstained"
    assert infer(rich, "مانتو ناشناخته", provider).status == "abstained"
    for insufficient in (populated("مانتو", 9), populated("مانتو", 12, 8), populated("کاور مانتو")):
        assert infer(insufficient, "مانتو").status == "abstained"
    limited = PersianCategoryResolver([rich], policy=LexicalResolverPolicy(max_candidate_visits=1))
    assert infer(rich, "مانتو", limited).reason == "insufficient_evidence"
