"""One tenant-supported product spelling may inform prediction, never rewrite retrieval."""

import pytest
from test_category_brands import branded, context_for
from test_category_discovery import populated, variants
from test_category_lexical_resolver import infer, named_catalog
from test_category_profiles import alias, build, product
from test_category_ranking import select

from search_platform.category_intelligence.contracts import CategoryQuery, ResolverInput
from search_platform.category_intelligence.lexical_resolver import PersianCategoryResolver
from search_platform.contracts.contextual_facets import ContextualFirst


@pytest.mark.parametrize(
    "query,formal,label",
    [
        ("زعفرون", "زعفران", "ادویه"),
        ("گلدون سفید", "گلدان", "باغبانی"),
        ("ریمیل ضد آب", "ریمل", "ریمل"),
        ("ريميل ضد آب", "ریمل", "ریمل"),
    ],
)
def test_supported_head_preserves_query_and_lexical_retrieval(query, formal, label):
    bundle = populated((label,), variants(1, formal))
    plan = select(bundle, ContextualFirst(q=query))
    assert plan.category_ids == ("node-1",)
    assert plan.title_spelling is None
    expected = ResolverInput(binding=bundle.snapshot.binding, query=CategoryQuery(text=query))
    assert plan.input_sha256 == expected.input_sha256
    result = infer(bundle, query)
    assert result.candidates[0].confidence.strength == "medium"
    assert "category_profile" in result.candidates[0].reasons


def test_colloquial_form_requires_independent_local_title_evidence():
    first = populated(("باغبانی",), variants(1, "گلدان"))
    second = populated(("باغبانی",), variants(1, "گلدان", 2), tenant="tenant-b")
    resolver = PersianCategoryResolver([first, second])
    assert infer(first, "گلدون", resolver).status == "predicted"
    assert infer(second, "گلدون", resolver).status == "abstained"
    assert select(named_catalog("گلدان"), ContextualFirst(q="گلدون")) is None
    fixed = populated(("باغبانی",), variants(1, "گلدان سفالی"))
    assert select(fixed, ContextualFirst(q="گلدون")) is None


def test_competing_titles_or_labels_block_correction_even_with_a_dominant_branch():
    labels = ("باغبانی", "دکور")
    competing = populated(labels, variants(1, "گلدان", 12) + variants(2, "گلدان", 3))
    conflicting = populated(("باغبانی", "گلدان"), variants(1, "گلدان"))
    for bundle in (competing, conflicting):
        assert select(bundle, ContextualFirst(q="گلدون")) is None


def test_literal_category_wins_and_known_terms_are_never_edited():
    literal = populated(("باغبانی", "گلدون"), variants(1, "گلدان"))
    assert select(literal, ContextualFirst(q="گلدون")).category_ids == ("node-2",)
    known = populated(("باغبانی", "کتاب"), variants(1, "گلدان") + variants(2, "قصه گلدون"))
    assert select(known, ContextualFirst(q="گلدون")) is None


def test_trailing_word_survives_the_profile_term_cap_for_spelling_protection():
    rows = variants(1, "گلدان") + variants(2, "قصه گلدون", 4)
    # 140 more frequent words outrank both words in the book titles.
    for first in "abcdefghij":
        for last in "abcdefghijklmn":
            rows.extend(variants(2, f"term{first}{last}"))
    bundle = populated(("باغبانی", "کتاب"), rows)
    artifact = bundle.artifact
    terms = artifact.by_category["node-2"].terms
    assert len(terms) == artifact.recipe.max_terms == 128
    assert all(term.term != "گلدون" for term in terms)
    assert artifact.title_phrases is not None
    retained = next(p for p in artifact.title_phrases if p.words == ("گلدون",))
    assert retained.support[0].documents == 4
    assert retained.support[0].first == 0
    assert infer(bundle, "گلدون").status == "abstained"


@pytest.mark.parametrize("count", [0, 2])
def test_competing_label_head_blocks_an_unlabeled_correction_even_without_titles(count):
    rows = variants(1, "گلدان", 10) + variants(2, "گلدان سفالی", count)
    bundle = populated(("باغبانی", "گلدان سفالی"), rows)
    for query in ("گلدان", "گلدون"):
        assert infer(bundle, query).status == "abstained"


def test_alias_cannot_hide_a_competing_label_head():
    ctx = named_catalog("باغبانی", "گلدان سفالی").snapshot
    items = [product(ctx, f"p{i}", f"گلدان مدل {i}", ("node-1",)) for i in range(10)]
    reviewed = alias(ctx, category_id="node-1", text="گلدان")
    bundle = build(ctx, items, aliases=[reviewed])
    assert infer(bundle, "گلدان").status == "ambiguous"
    assert infer(bundle, "گلدون").status == "abstained"


def test_exact_label_still_wins_over_a_sparse_longer_label():
    # Six of eight starts meets the 75% dominance threshold exactly.
    rows = variants(1, "ریمل", 6) + variants(2, "ریمل ابرو", 2)
    bundle = populated(("ریمل", "ریمل ابرو"), rows)
    for query in ("ریمل", "ریمیل ضد آب"):
        assert select(bundle, ContextualFirst(q=query)).category_ids == ("node-1",)


@pytest.mark.parametrize("primary,secondary", [(5, 2), (10, 3)])
def test_spelling_requires_dominance_and_no_competing_recurring_start(primary, secondary):
    # 5/7 misses dominance. 10/13 clears it, but both branches recur.
    rows = variants(1, "ریمل", primary) + variants(2, "ریمل ابرو", secondary)
    bundle = populated(("ریمل", "ریمل ابرو"), rows)
    assert select(bundle, ContextualFirst(q="ریمیل ضد آب")) is None


def test_internal_yeh_requires_both_literal_taxonomy_and_recurring_titles():
    for bundle in (named_catalog("ریمل"), populated(("آرایش",), variants(1, "ریمل"))):
        assert select(bundle, ContextualFirst(q="ریمیل ضد آب")) is None


def test_brand_is_not_a_misspelled_product():
    ctx = context_for()
    items = [product(ctx, f"p{i}", f"ریمل مدل {i}", ("mascara",)) for i in range(5)]
    bundle = build(ctx, [*items, branded(ctx, "ریمیل")])
    assert select(bundle, ContextualFirst(q="ریمیل")) is None


@pytest.mark.parametrize("query", ["بدون گلدون", "گلدون A12", "گلدون زنانه", "گلدیون"])
def test_constraints_identifiers_and_chained_edits_cannot_authorize_a_prediction(query):
    bundle = populated(("باغبانی",), variants(1, "گلدان"))
    assert select(bundle, ContextualFirst(q=query)) is None
