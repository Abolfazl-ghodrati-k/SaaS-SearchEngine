"""Pure Step 7 tests. Never call a serving application or external dependency."""

from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_category_lexical_resolver import catalog
from test_category_profiles import product
from test_category_ranking import select

from search_platform.category_intelligence.profiles import ProfileAttribute
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.product_intelligence.attributes import AttributeExtractor
from search_platform.product_intelligence.preferences import (
    PreferencePlan,
    PreferencePolicy,
    compare,
    prepare,
    rank,
)


def by_field(values):
    return {entry.field: entry.values for entry in values}


@pytest.fixture
def extractor():
    return AttributeExtractor(catalog().snapshot, ["متفرقه", "سامسونگ", "نیو", "نیو بالانس", "کفش"])


def test_persian_features_and_longest_local_brand_preserve_input(extractor):
    q = "  كفش نيُو بالانس مردونه رنگ سرمه‌ای سايز ۴٢  "
    features = extractor.query(q)
    assert features.type_tokens == ("کفش",)
    assert by_field(features.signals) == {
        "brand": ("نیو بالانس",),
        "size": ("42",),
        "color": ("navy",),
        "audience": ("men",),
    }
    assert features == extractor.query(q)
    assert "brand" not in by_field(extractor.query("کفش متفرقه").signals)


@pytest.mark.parametrize(
    "q,expected",
    [
        ("کفش كوچيك", {"size": ("s",)}),
        ("کفش سایز ۴۲٫۵", {"size": ("42.5",)}),
        ("کفش سایز ایکس لارج", {"size": ("xl",)}),
        ("black shoes size XL", {"color": ("black",), "size": ("xl",)}),
        ("کفش رنگ کرم", {"color": ("cream",)}),
        ("کیف قهوه‌ای", {"color": ("brown",)}),
        ("قهوه", {}),
        ("کرم دست", {}),
        ("آبی", {}),
        ("قرمز و مشکی", {}),
        ("کفش سبز یا زرد", {}),
        ("کفش مدل XL", {}),
        ("کفش AB-42", {}),
        ("کفش مدل ۴۲", {}),
        ("کفش XL-400", {}),
        ("میز سایز ۴۲ سانتی متر", {}),
        ("کفش قرمز نمیخوام", {}),
        ("کفش قرمز نمی خواهم", {}),
        ("کفش بدون رنگ سبز", {}),
        ("کفش " * 65 + "قرمز", {}),
    ],
)
def test_preference_controls(extractor, q, expected):
    assert by_field(extractor.query(q).signals) == expected


def test_product_prefers_structured_values_and_ignores_unsupported_fields(extractor):
    item = product(
        extractor.snapshot,
        "i",
        title="کفش قرمز سایز ۴۰ سامسونگ",
        attributes=(
            ProfileAttribute(key="color", values=("blue", "سبز")),
            ProfileAttribute(key="ink_color", values=("قرمز",)),
            ProfileAttribute(key="size", values=("یونیورسال",)),
            ProfileAttribute(key="brand", values=("متفرقه",)),
        ),
    )
    assert by_field(extractor.product(item)) == {"color": ("blue", "green")}
    assert extractor.product(item)[0].origin == "structured"
    assert item.title.startswith("کفش قرمز")
    assert not extractor.product(product(extractor.snapshot, "j", title="کفش مشکی قرمز"))


def test_local_brand_vocabulary_and_scope_are_isolated():
    a, b = catalog(), catalog("tenant-b", variant=True)
    item = product(a.snapshot, "a", attributes=(ProfileAttribute(key="brand", values=("برندنو",)),))
    first = AttributeExtractor.from_catalog(a.snapshot, [item])
    second = AttributeExtractor(b.snapshot)
    assert first.revision != second.revision
    assert "brand" in by_field(first.query("کفش برندنو").signals)
    assert not second.query("کفش برندنو").signals
    for changes in (
        {"tenant_id": "other"},
        {"source_id": "other"},
        {"generation_id": uuid4()},
        {"category_ids": ("bad",)},
    ):
        with pytest.raises(ValueError, match="outside"):
            first.product(item.model_copy(update=changes))
    with pytest.raises(ValueError, match="outside"):
        AttributeExtractor.from_catalog(b.snapshot, [item])


@pytest.mark.parametrize("variant", [False, True])
def test_two_catalogs_preserve_primary_intent_and_rank_within_it(variant):
    bundle = catalog("tenant-b" if variant else "tenant-a", variant=variant)
    extractor = AttributeExtractor(bundle.snapshot)
    request = ContextualFirst(q="کتونی قرمز")
    category = select(bundle, request)
    plan = prepare(extractor, request, category)
    assert plan is not None
    target = ("sport",) if variant else ("sneakers",)

    def row(id, title, color=None, categories=target, score=1.0):
        attributes = () if color is None else (ProfileAttribute(key="color", values=(color,)),)
        return product(bundle.snapshot, id, title, categories, attributes=attributes), score

    candidates = [
        row("a", "کفش قرمز", "blue"),
        row("b", "کفش"),
        row("c", "کفش", "زرشکی"),
        row("d", "کفش سرخ"),
        row("e", "کفش", "red"),
        row("f", "شمع قرمز", "red", (), 1e9),
    ]
    result = rank(extractor, request, plan, candidates)
    assert [r.item_id for r in result] == ["e", "d", "c", "b", "a", "f"]
    assert [r.comparisons[0].outcome for r in result[:-1]] == [
        "match",
        "match",
        "alternative",
        "unknown",
        "mismatch",
    ]
    assert all(abs(r.final_score - r.base_score) <= 0.100001 for r in result)
    assert result[-1].comparisons == ()
    assert result[3].base_score == result[3].final_score
    restored = PreferencePlan.model_validate_json(plan.model_dump_json())
    assert plan.version == restored.version
    assert rank(extractor, request, restored, reversed(candidates)) == result
    with pytest.raises(ValueError, match="changed"):
        rank(extractor, ContextualFirst(q=request.q, size=8), plan, candidates)
    with pytest.raises(ValueError, match="changed"):
        rank(AttributeExtractor(bundle.snapshot, ["برندنو"]), request, plan, candidates)
    with pytest.raises(ValueError, match="Duplicate"):
        rank(extractor, request, plan, candidates * 2)
    for invalid in [float("inf"), float("nan"), -0.01]:
        with pytest.raises(ValueError, match="invalid"):
            rank(extractor, request, plan, [row("i", "کفش", score=invalid)])


def test_related_audiences_and_different_size_systems(extractor):
    q = extractor.query("کفش دخترانه سایز ۴۲")
    item = product(extractor.snapshot, "p", title="کفش بچگانه سایز L")
    scores = compare(q, extractor.product(item), PreferencePolicy())
    assert [entry.outcome for entry in scores] == ["unknown", "alternative"]
    assert scores[0].adjustment == 0


def test_review_controls_and_invalid_plans_cannot_override_the_request():
    bundle = catalog()
    extractor = AttributeExtractor(bundle.snapshot)
    request = ContextualFirst(q="کفش قرمز")
    category = select(bundle, request)
    for opts in (
        {"text_mode": "all_words"},
        {"sort": {"field": "identifier", "direction": "desc"}},
        {"category_scopes": ["shoes"]},
        {"grouping": "canonical_group"},
        {"protected_identifiers": [{"field": "sku", "value": "X-1"}]},
    ):
        assert prepare(extractor, ContextualFirst(q=request.q, **opts), category) is None
    assert prepare(extractor, request, None) is None
    assert prepare(extractor, request, category, PreferencePolicy(color=0)) is None
    with pytest.raises(ValidationError):
        PreferencePolicy(cap=0.13)
    for wrong in (
        AttributeExtractor(catalog("other").snapshot),
        AttributeExtractor(catalog().snapshot),
    ):
        with pytest.raises(ValueError, match="catalog"):
            prepare(wrong, request, category)
    with pytest.raises(ValueError, match="query"):
        prepare(extractor, ContextualFirst(q="کفش مشکی"), category)
    stale = category.proofs[0].model_copy(update={"head_revision": 8})
    with pytest.raises(ValueError, match="proof"):
        prepare(extractor, request, category.model_copy(update={"proofs": (stale,)}))


def test_multiple_weights_combined_cap_and_tie_break():
    bundle = catalog()
    extractor = AttributeExtractor(bundle.snapshot)
    request = ContextualFirst(q="کفش مشکی سایز ۴۲")
    category = select(bundle, request)
    assert category is not None

    def item(identifier, color, size):
        return product(
            bundle.snapshot,
            identifier,
            "کفش",
            attributes=(
                ProfileAttribute(key="color", values=(color,)),
                ProfileAttribute(key="size", values=(size,)),
            ),
        ), 2.0

    candidates = [
        item("c", "سیاه", "۴۲"),
        item("b", "قرمز", "42"),
        item("a", "مشکی", "۴۰"),
        item("d", "black", "42"),
    ]
    for policy, expected in [
        (PreferencePolicy(size=0.25), ["c", "d", "a", "b"]),
        (PreferencePolicy(color=0.25), ["c", "d", "b", "a"]),
    ]:
        plan = prepare(extractor, request, category, policy)
        rows = rank(extractor, request, plan, candidates)
        assert [r.item_id for r in rows] == expected
        assert rows[0].final_score - rows[0].base_score == pytest.approx(policy.cap)
        assert [c.outcome for c in rows[0].comparisons] == ["match", "match"]


def test_catalog_feature_extraction_never_uses_unrelated_attribute_keys(extractor):
    p = product(
        extractor.snapshot,
        "id",
        "خودکار",
        attributes=(
            ProfileAttribute(key="body_color", values=("قرمز",)),
            ProfileAttribute(key="ink_color", values=("آبی",)),
            ProfileAttribute(key="model", values=("XL",)),
        ),
    )
    assert extractor.product(p) == ()
    assert not extractor.query("کفش قرمز یا زرد").signals


@pytest.mark.parametrize("spec", ["۳۵×۲۵", "35 * 25", "۳۵ در ۲۵", "35 x 25", "35-39", "۳۵ تا ۳۹"])
def test_dimensions_and_ranges_are_not_a_single_size(extractor, spec):
    title = "تخته سایز " + spec + " سانتی متر"
    assert not extractor.query(title).signals
    assert not extractor.product(product(extractor.snapshot, "dims", title))


def test_model_name_does_not_imply_color_and_explicit_marker_resumes(extractor):
    title = "شامپو مدل چای سبز"
    assert "color" not in by_field(extractor.product(product(extractor.snapshot, "sh", title)))
    assert "color" not in by_field(extractor.query(title).signals)
    marked = title + " رنگ آبی"
    assert by_field(extractor.product(product(extractor.snapshot, "sh", marked)))["color"] == (
        "blue",
    )
    assert by_field(extractor.query(marked).signals)["color"] == ("blue",)
