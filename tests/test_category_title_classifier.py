"""Profile-trained backoff must stay within the current catalog and budget."""

import pytest
from test_category_discovery import populated, variants
from test_category_lexical_resolver import infer
from test_category_ranking import generation, select
from test_category_resolver import claims
from test_persian_normalization import _artifact

from search_platform.category_intelligence.lexical_resolver import (
    LexicalResolverPolicy,
    PersianCategoryResolver,
)
from search_platform.category_intelligence.ranking import replay_plan
from search_platform.contracts.contextual_facets import ContextualFirst


def test_local_frequency_and_audience_break_a_tie_without_cross_tenant_reuse():
    a = populated(
        ("کاپشن پسرانه", "کاپشن دخترانه"), variants(1, "کاپشن", 9) + variants(2, "کاپشن", 10)
    )
    b = populated(
        ("کاپشن دخترانه", "کاپشن پسرانه"),
        variants(1, "کاپشن", 10) + variants(2, "کاپشن", 9),
        tenant="tenant-b",
    )
    resolver = PersianCategoryResolver([a, b])
    for catalog, target in [(a, "node-1"), (b, "node-2")]:
        result = infer(catalog, "کاپشن فانتزی پسرانه", resolver)
        assert result.status == "predicted"
        assert result.candidates[0].category_id == target
    limited = PersianCategoryResolver([a], policy=LexicalResolverPolicy(max_candidate_visits=1))
    assert infer(a, "کاپشن فانتزی پسرانه", limited).status == "abstained"


@pytest.mark.parametrize(
    "query",
    [
        "کاپشن زژژ",
        "کاپشن بدون کلاه",
        "کاپشن A34",
        "کاپشن و شلوار",
        "کاپشن ۳ لیتری",
        "کاپشن پسرانه دخترانه",
    ],
)
def test_unexplained_or_conflicting_context_cannot_authorize_backoff(query):
    catalog = populated(
        ("کاپشن مردانه", "کاپشن زنانه"), variants(1, "کاپشن", 8) + variants(2, "کاپشن", 9)
    )
    assert select(catalog, ContextualFirst(q=query)) is None


def test_corrected_head_requires_titles_and_cannot_change_other_words_in_replay():
    catalog = populated(("مسواک",), variants(1, "مسواک", 6))
    request = ContextualFirst(q="مصواک نرم")
    plan = select(catalog, request)
    assert plan.title_context == "مسواک نرم"
    args = (claims(), generation(catalog), _artifact(rich=True), request)
    raw = plan.model_dump(mode="json")
    assert replay_plan(raw, *args) == plan
    with pytest.raises(ValueError):
        replay_plan(raw | {"title_context": "مسواک سفت"}, *args)
    # The existing reviewed homophone can infer an exact taxonomy label.
    # Without enough titles it must not admit additional corrected matches.
    sparse = select(populated(("مسواک",), variants(1, "مسواک", 2)), request)
    assert sparse.schema_version == "category-priority-4"
    assert sparse.title_context == request.q


def test_target_category_does_not_authorize_an_accessory_boost():
    catalog = populated(("عینک زنانه",), variants(1, "بند عینک", 10))
    assert select(catalog, ContextualFirst(q="بند عینک دست ساز")) is None


def test_supported_literal_product_family_preserves_both_adult_branches():
    catalog = populated(
        ("هودی زنانه", "هودی مردانه"), variants(1, "هودی زنانه", 9) + variants(2, "هودی مردانه", 8)
    )
    plan = select(catalog, ContextualFirst(q="هودی کلاه دار"))
    assert set(plan.category_ids) == {"node-1", "node-2"}


@pytest.mark.parametrize("count, expand", [(9, True), (10, False)])
def test_spacing_expansion_only_when_literal_titles_are_sparse(count, expand):
    rows = variants(1, "تی شرت زنانه", count) + variants(1, "تیشرت زنانه", 12)
    bundle = populated(("تی شرت زنانه",), rows)
    plan = select(bundle, ContextualFirst(q="تی شرت زنانه"))
    assert plan.title_spelling == ("تیشرت زنانه" if expand else None)


def test_correction_cannot_displace_a_stronger_literal_suffix():
    catalog = populated(("فکری",), variants(1, "بازی فکری", 12) + variants(1, "اسباب بازی", 8))
    assert select(catalog, ContextualFirst(q="اصباب بازی فکری")) is None


def test_audience_alone_cannot_choose_a_rare_unlabelled_branch():
    catalog = populated(
        ("ساعت مردانه", "اکسسوری پسرانه"), variants(1, "ساعت مچی", 60) + variants(2, "ساعت مچی", 4)
    )
    assert select(catalog, ContextualFirst(q="ساعت مچی پسرانه")) is None


def test_literal_audience_prefix_survives_modifier_normalization():
    catalog = populated(
        ("سرپوش مردانه", "اکسسوری نوزاد"),
        variants(1, "کلاه", 80) + variants(2, "کلاه نوزادی", 6),
    )
    plan = select(catalog, ContextualFirst(q="کلاه نوزادی نخی"))
    assert plan.category_ids == ("node-2",)
