"""Selectable meanings use tenant labels and an optional explicit category ID."""

import asyncio
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_category_lexical_resolver import named_catalog
from test_category_profiles import build, product
from test_category_ranking import generation, select
from test_category_resolver import claims, snapshot

from search_platform.category_intelligence.ranking import CategoryRankingService
from search_platform.contracts.contextual_facets import ContextualFirst


def test_choice_is_optional_and_cannot_override_another_scope_or_search_mode():
    assert "category_choice" not in ContextualFirst(q="قلم").model_dump()
    request = ContextualFirst(q="قلم", category_choice="node-3")
    assert ContextualFirst.model_validate_json(request.model_dump_json()) == request
    for changes in (
        {"category_scopes": ["pens"]},
        {"profile_id": "pens"},
        {"grouping": "canonical_group"},
        {"text_mode": "all_words"},
        {"category_choice": []},
        {"category_choice": ""},
    ):
        with pytest.raises(ValidationError):
            ContextualFirst.model_validate(request.model_dump() | changes)


@pytest.mark.parametrize("same_parent", [False, True])
def test_repeated_leaf_names_use_their_own_tenant_ancestors(same_parent):
    first, second, left, right = named_catalog(
        "هنر", "دیجیتال", "قلم ویژه", "قلم ویژه"
    ).snapshot.taxonomy.nodes
    ctx = snapshot(
        nodes=[
            first,
            second,
            left.model_copy(update={"parent_id": first.category_id}),
            right.model_copy(
                update={"parent_id": first.category_id if same_parent else second.category_id}
            ),
        ]
    )
    bundle = build(
        ctx,
        [
            product(ctx, f"{i}-{j}", f"قلم ویژه مدل {j}", (f"node-{i}",))
            for i in (3, 4)
            for j in range(5)
        ],
    )
    plan = select(bundle, ContextualFirst(q="قلم"))
    assert plan.schema_version == "category-meanings-1"
    service = CategoryRankingService([bundle])
    gen = generation(bundle)
    try:
        labels = service.suggestion_labels(claims(), gen, plan)
        assert labels == (
            {} if same_parent else {"node-3": "قلم ویژه · هنر", "node-4": "قلم ویژه · دیجیتال"}
        )
        assert service.suggestion_labels(claims("other"), gen, plan) == {}
        assert service.suggestion_labels(claims(), gen | {"generation_id": uuid4()}, plan) == {}
    finally:
        assert asyncio.run(service.aclose())
