"""Step 5. Query-time support, evidence order and equal-priority families."""

import pytest
from test_category_discovery import populated, variants
from test_category_lexical_resolver import infer, named_catalog
from test_category_profiles import build, product
from test_category_ranking import generation, select
from test_category_resolver import claims, snapshot
from test_persian_normalization import _artifact

from search_platform.category_intelligence.lexical_resolver import (
    LexicalResolverPolicy,
    PersianCategoryResolver,
)
from search_platform.category_intelligence.ranking import (
    CategoryBoostPlan,
    apply_boost,
    replay_plan,
)
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.contracts.errors import AcceptanceError
from search_platform.search.category_meanings import MeaningPage


@pytest.fixture(scope="module")
def jeans():
    return populated(
        ("شلوار جین زنانه", "شلوار جین مردانه", "پوشاک"),
        variants(1, "شلوار جین زنانه", 9)
        + variants(2, "شلوار جین مردانه", 5)
        + variants(3, "شلوار جین", 3)
        + variants(3, "پیراهن", 15),
    )


@pytest.mark.parametrize("text", ["شلوار جین آبی", "شلوار جین"])
def test_audience_variants_have_one_equal_membership_function(jeans, text):
    answer = infer(jeans, text)
    assert answer.family.label == "شلوار جین"
    plan = select(jeans, ContextualFirst(q=text))
    assert plan.schema_version == "category-priority-1"
    assert plan.category_ids == ("node-1", "node-2")
    body = {"query": {"match": {"title": text}}}
    score = apply_boost(body, plan)["query"]["bool"]["must"][0]["function_score"]
    assert score["score_mode"] == "max"
    assert score["functions"] == [
        {"filter": {"terms": {"category_ids": ["node-1", "node-2"]}}, "weight": 1.0},
        {"weight": 0.0},
    ]
    assert score["query"]["script_score"]["query"] == body["query"]


@pytest.mark.parametrize(
    ("text", "category"), [("شلوار جین زنانه آبی", "node-1"), ("شلوار جین مردونه", "node-2")]
)
def test_explicit_audience_wins(jeans, text, category):
    assert select(jeans, ContextualFirst(q=text)).category_ids == (category,)


@pytest.mark.parametrize(
    "text",
    ["شلوار جین کودکانه", "شلوار جین بچگانه", "شلوار جین ناشناخته", "شلوار جین زنانه مردانه"],
)
def test_unsupported_qualifiers_do_not_get_mixed(jeans, text):
    assert select(jeans, ContextualFirst(q=text)) is None


def test_audience_children_share_the_type_inherited_from_their_parent():
    original = named_catalog("ترازسنج", "مردانه", "زنانه").snapshot.taxonomy.nodes
    ctx = snapshot(
        "tenant-a",
        nodes=[original[0], *(n.model_copy(update={"parent_id": "node-1"}) for n in original[1:])],
    )
    items = [
        product(ctx, f"{i}-{j}", f"ترازسنج مدل {j}", (f"node-{i}",))
        for i in [2, 3]
        for j in range(5)
    ]
    bundle = build(ctx, items)
    assert {m.category_id for m in infer(bundle, "ترازسنج").family.members} == {"node-2", "node-3"}
    assert select(bundle, ContextualFirst(q="ترازسنج زنانه")).category_ids == ("node-3",)


def test_three_unrelated_readings_in_evidence_order_without_a_shared_rule():
    labels = ("نقشگر هنری", "نقشگر دیجیتال", "نقشگر صنعتی", "نقشگر پزشکی")
    bundle = populated(
        labels,
        sum(
            (
                variants(i, label, n)
                for i, (label, n) in enumerate(zip(labels, (4, 9, 3, 2), strict=True), 1)
            ),
            [],
        ),
    )
    result = infer(bundle, "نقشگر", PersianCategoryResolver([bundle], rules=()))
    assert result.family is None and result.schema_version == "1.2"
    assert [c.category_id for c in result.candidates] == ["node-2", "node-1", "node-3"]
    plan = select(bundle, ContextualFirst(q="نقشگر"))
    assert plan.category_ids == ("node-2", "node-1", "node-3")
    assert select(bundle, ContextualFirst(q="نقشگر دیجیتال")).category_ids == ("node-2",)
    assert infer(bundle, "نقشگر", explicit_category_ids=("node-1",)).reason == "explicit_category"
    assert infer(bundle, "نقشگر", protected_identifier=True).reason == "protected_identifier"


def test_title_only_readings_share_no_index_group_or_dictionary():
    bundle = populated(
        ("هنر", "کودک", "سفر"),
        variants(1, "پرنگار کوچک", 5)
        + variants(2, "پرنگار بزرگ", 4)
        + variants(3, "پرنگار", 3)
        + variants(3, "کوله", 6),
    )
    plan = select(bundle, ContextualFirst(q="پرنگار"))
    assert plan.schema_version == "category-meanings-1" and plan.category_ids == (
        "node-1",
        "node-2",
    )


@pytest.mark.parametrize("n", [1, 2])
def test_weak_starts_or_late_mentions_do_not_qualify(n):
    bundle = populated(
        ("نقشگر هنری", "نقشگر صنعتی"),
        variants(1, "نقشگر هنری", n)
        + variants(2, "نقشگر صنعتی", n)
        + variants(1, "جلد نقشگر")
        + variants(2, "جعبه نقشگر"),
    )
    assert select(bundle, ContextualFirst(q="نقشگر")) is None


def test_tenant_evidence_and_caps_do_not_leak():
    labels = ("قلم نوشتاری", "قلم لمسی", "قلم مو")
    first = populated(labels, variants(1, labels[0], 3) + variants(2, labels[1], 5))
    second = populated(
        labels, variants(1, labels[0], 4) + variants(3, labels[2], 6), tenant="tenant-b"
    )
    resolver = PersianCategoryResolver([first, second])
    for bundle, expected in [(first, ["node-2", "node-1"]), (second, ["node-3", "node-1"])]:
        assert [c.category_id for c in infer(bundle, "قلم", resolver).candidates] == expected
    limited = PersianCategoryResolver([first], policy=LexicalResolverPolicy(max_candidates=1))
    assert infer(first, "قلم", limited).reason == "insufficient_evidence"
    assert select(first, ContextualFirst(q="قلم و دفتر")) is None


def test_meaning_plan_preserves_evidence_order_and_rejects_invalid_replay():
    bundle = populated(
        ("قلم مو", "قلم لمسی"), variants(1, "قلم مو", 3) + variants(2, "قلم لمسی", 7)
    )
    request = ContextualFirst(q="قلم")
    plan = select(bundle, request)
    raw = plan.model_dump(mode="json")
    assert replay_plan(raw, claims(), generation(bundle), _artifact(rich=True), request) == plan
    assert raw["category_ids"] == ["node-2", "node-1"]
    for ids in (["node-2"], ["node-1", "node-1"], ["node-2", "foreign"]):
        with pytest.raises(ValueError):
            CategoryBoostPlan.model_validate_json(
                plan.model_copy(update={"category_ids": tuple(ids)}).model_dump_json()
            )
    with pytest.raises(ValueError):
        replay_plan(raw, claims("other"), generation(bundle), _artifact(rich=True), request)


@pytest.mark.parametrize("boundary", [[["x", "x"], None], [["x"], [1.2, "x"]], ["x"], [[], None]])
def test_broken_combined_boundaries_fail_closed(boundary):
    with pytest.raises(AcceptanceError):
        MeaningPage(("a", "b"), 1, 1).prepare({}, boundary, [])


def test_one_supported_branch_beats_a_weak_sibling():
    bundle = populated(
        ("نقشگر هنری", "نقشگر صنعتی"), variants(1, "نقشگر هنری", 3) + variants(2, "نقشگر صنعتی", 2)
    )
    assert select(bundle, ContextualFirst(q="نقشگر")).category_ids == ("node-1",)


def test_too_many_independent_meanings_abstain_without_truncating():
    labels = ("نقشگر هنری", "نقشگر دیجیتال", "نقشگر صنعتی", "نقشگر پزشکی")
    rows = [row for i, label in enumerate(labels, 1) for row in variants(i, label)]
    assert select(populated(labels, rows), ContextualFirst(q="نقشگر")) is None


def test_ordered_sibling_relation_needs_a_shared_parent_and_title_support():
    original = named_catalog(
        "هنر", "سازهای زهی", "گیتار", "ویولن", "سیم آلات موسیقی", "دفتر"
    ).snapshot.taxonomy.nodes
    ctx = snapshot(
        nodes=[
            node.model_copy(update={"parent_id": parent})
            for node, parent in zip(
                original, (None, "node-1", "node-2", "node-2", "node-1", "node-1"), strict=True
            )
        ]
    )
    for count in (2, 3):
        titles = ["سیم گیتار"] * count + ["سیم بلند"] * 4
        bundle = build(
            ctx,
            [
                product(ctx, f"p{i}", f"{title} کد {i}", ("node-5",))
                for i, title in enumerate(titles)
            ],
        )
        plan = select(bundle, ContextualFirst(q="سیم ویولن"))
        if count == 2:
            assert plan is None
        else:
            assert plan.category_ids == ("node-5",)
        assert select(bundle, ContextualFirst(q="سیم دفتر")) is None
        assert select(bundle, ContextualFirst(q="سیم و ویولن")) is None
        assert select(bundle, ContextualFirst(q="ویولن سیم")) is None
        assert select(bundle, ContextualFirst(q="ویولن")).category_ids == ("node-4",)
