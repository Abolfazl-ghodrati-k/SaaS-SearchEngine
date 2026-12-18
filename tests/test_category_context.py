"""Context-aware correction, precise-product protection and stable V2 replay."""

import asyncio
from copy import deepcopy

import pytest
from test_category_discovery import populated, variants
from test_category_ranking import generation, select
from test_category_resolver import claims
from test_persian_normalization import _artifact

from search_platform.category_intelligence.ranking import (
    CategoryRankingService,
    apply_boost,
    replay_plan,
)
from search_platform.contracts.contextual_facets import ContextualFirst


def test_corrected_family_scopes_the_extra_branch_and_preserves_filters():
    bundle = populated(
        ("گلدان", "گلدان دست ساز", "سفال"),
        variants(1, "گلدان", 6) + variants(2, "گلدان دست ساز", 4) + variants(3, "گلدان", 6),
    )
    request = ContextualFirst(q="گلدون")
    plan = select(bundle, request)
    assert plan.category_ids == ("node-1", "node-2")
    assert plan.title_context == "گلدان"
    body = {
        "query": {
            "bool": {
                "should": [{"match": {"title": request.q}}],
                "minimum_should_match": 1,
                "filter": [{"term": {"tenant_id": "tenant-a"}}],
            }
        }
    }
    original = deepcopy(body)
    boosted = apply_boost(body, plan)
    lexical = boosted["query"]["bool"]["must"][0]["function_score"]["query"]["script_score"][
        "query"
    ]["bool"]
    assert body == original
    assert lexical["filter"] == body["query"]["bool"]["filter"]
    assert lexical["should"][:-1] == body["query"]["bool"]["should"]
    assert lexical["should"][-1]["bool"]["filter"] == [
        {"terms": {"category_ids": ["node-1", "node-2"]}}
    ]
    assert select(bundle, ContextualFirst(q="بدون گلدون")) is None


def test_dominant_reviewed_type_with_narrower_inventory():
    rows = variants(1, "ریمل", 17) + variants(2, "ریمل ابرو", 3)
    bundle = populated(("ریمل", "ریمل ابرو"), rows)
    request = ContextualFirst(q="ریمیل ضد آب")
    plan = select(bundle, request)
    assert plan.category_ids == ("node-1",)
    assert plan.title_context == "ریمل ضد اب"
    assert select(populated(("ریمل", "لوازم"), rows), request) is None
    assert select(bundle, ContextualFirst(q=request.q, text_mode="all_words")) is None

    async def verify():
        service = CategoryRankingService([bundle])
        try:
            result = await service.resolve(
                claims(), generation(bundle), request, searches_title=False
            )
            assert result.title_context is None
        finally:
            assert await service.aclose()

    asyncio.run(verify())


def test_contextual_alias_requires_the_pair_and_preserves_audience_on_replay():
    bundle = populated(
        ("شلوار جین زنانه", "شلوار جین مردانه"),
        variants(1, "شلوار جین زنانه") + variants(2, "شلوار جین مردانه"),
    )
    request = ContextualFirst(q="شلوار لی زنانه")
    plan = select(bundle, request)
    assert plan.category_ids == ("node-1",)
    assert plan.title_context == "شلوار جین زنانه"
    assert select(bundle, ContextualFirst(q="لی")) is None
    assert select(bundle, ContextualFirst(q="شلوار لی بچگانه")) is None
    assert select(bundle, ContextualFirst(q="شلوار لی")).category_ids == ("node-1", "node-2")
    original = plan.model_dump(mode="json")
    args = (claims(), generation(bundle), _artifact(rich=True), request)
    assert replay_plan(original, *args) == plan
    for tampered in ("شلوار جین مردانه", "شلوار جین", "کتاب"):
        with pytest.raises(ValueError):
            replay_plan(original | {"title_context": tampered}, *args)


def test_literal_alias_inventory_beats_language_rule():
    bundle = populated(
        ("شلوار لی", "شلوار جین"), variants(1, "شلوار لی") + variants(2, "شلوار جین")
    )
    plan = select(bundle, ContextualFirst(q="شلوار لی"))
    assert plan.category_ids == ("node-1",)
    assert plan.schema_version != "category-corrected-1"


def test_accessory_membership_alone_never_proves_compatibility():
    bundle = populated(("قاب گوشی",), variants(1, "قاب گوشی"))
    plan = select(bundle, ContextualFirst(q="قاب گوشی"))
    query = {"query": {"match": {"title": "قاب گوشی"}}}
    fn = apply_boost(query, plan)["query"]["bool"]["must"][0]["function_score"]
    assert fn["query"]["script_score"]["query"] == query["query"]
    assert len(fn["functions"]) == 2
    assert fn["functions"][1]["filter"]["bool"]["filter"][0]["match"]["title"]["operator"] == "and"


def test_alias_preserves_a_specific_inventory_subtype():
    rows = variants(1, "رژ لب مایع") + variants(2, "رژ لب جامد")
    bundle = populated(("رژ لب مایع", "رژ لب جامد"), rows)
    plan = select(bundle, ContextualFirst(q="روژ لب مایع"))
    assert plan.title_context == "رژ لب مایع"
    assert plan.category_ids == ("node-1",)


def test_literal_compound_can_protect_a_match_outside_the_selected_branch():
    bundle = populated(("کیف پول مردانه",), variants(1, "کیف پول", 6))
    request = ContextualFirst(q="کیف پول چرمی")
    plan = select(bundle, request)
    assert plan.title_context == request.q
    query = {"query": {"match": {"title": request.q}}}
    fn = apply_boost(query, plan)["query"]["bool"]["must"][0]["function_score"]
    assert fn["query"]["script_score"]["query"] == query["query"]
    assert [entry["weight"] for entry in fn["functions"]] == [0.0, 1.0]
    best = max(fn["functions"], key=lambda f: f["weight"])
    assert best["filter"]["bool"]["filter"] == [
        {"match": {"title": {"query": request.q, "operator": "and"}}}
    ]


@pytest.mark.parametrize("detail", ["سرمه ای", "ielts", "نخی"])
def test_specific_details_block_generic_membership_priority(detail):
    bundle = populated(("کیف پول مردانه",), variants(1, "کیف پول", 6))
    plan = select(bundle, ContextualFirst(q="کیف پول چرمی"))
    context = f"کیف پول {detail}"
    plan = plan.model_copy(update={"title_context": context})
    body = apply_boost({"query": {"match": {"title": context}}}, plan)
    fn = body["query"]["bool"]["must"][0]["function_score"]
    assert [entry["weight"] for entry in fn["functions"]] == [0.0, 1.0]


def test_size_match_alone_cannot_displace_a_shirt_for_the_requested_audience():
    bundle = populated(("پیراهن مردانه",), variants(1, "پیراهن مردانه", 6))
    plan = select(bundle, ContextualFirst(q="پیراهن مردانه سایز XL"))
    body = apply_boost({"query": {"match": {"title": "پیراهن مردانه سایز XL"}}}, plan)
    fn = body["query"]["bool"]["must"][0]["function_score"]
    partial = [entry for entry in fn["functions"] if 0 < entry["weight"] < 1]
    assert partial
    for entry in partial:
        filters = entry["filter"]["bool"]["filter"]
        assert {"terms": {"category_ids": ["node-1"]}} in filters
        assert {"match": {"title": {"query": "مردانه", "operator": "and"}}} in filters


def test_accessory_target_and_child_audience_cannot_be_replaced_by_a_generic_category():
    for label, query in (("قاب گوشی", "قاب گوشی"), ("پازل", "پازل کودک")):
        bundle = populated((label,), variants(1, query))
        plan = select(bundle, ContextualFirst(q=query))
        fn = apply_boost({"query": {"match": {"title": query}}}, plan)["query"]["bool"]["must"][0][
            "function_score"
        ]
        assert [f["weight"] for f in fn["functions"]] == [0.0, 1.0]


def test_partial_attributes_and_unrequested_parts_cannot_override_the_product():
    catalog = populated(("مداد چشم",), variants(1, "مداد چشم"))
    plan = select(catalog, ContextualFirst(q="مداد چشم مشکی"))
    body = apply_boost({"query": {"match": {"title": "مداد چشم مشکی"}}}, plan)
    fn = body["query"]["bool"]["must"][0]["function_score"]
    partial = next(entry for entry in fn["functions"] if entry["weight"] == 0.75)
    assert {"terms": {"category_ids": ["node-1"]}} in partial["filter"]["bool"]["filter"]
    complete = next(entry for entry in fn["functions"] if entry["weight"] == 1.0)
    excluded = complete["filter"]["bool"]["must_not"][0]["match"]["title"].split()
    assert {"طرح", "میخ", "یدکی"} <= set(excluded)
