"""Catalog evidence and negative checks never invent identifier equivalence."""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from search_platform.configuration.alias_candidate_compatibility import checker
from search_platform.configuration.alias_suggestions import suggest
from search_platform.configuration.query_aliases import compile_aliases
from search_platform.contracts.contextual_facets import QueryAliasRule
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.search_tuning import AliasPreview
from search_platform.search.tuning_preview_diagnostics import diagnostics


def test_declared_brand_aliases_extend_candidates_and_exclude_unsafe_evidence():
    records = [
        {"id": "independent", "name": "Acme", "aliases": ["اکمه", "A15", "GB", "acme"]},
        {"id": "same", "name": "Acme", "aliases": ["اکمه"]},
    ]
    before = deepcopy(records)
    values = suggest([], [], declared=records)
    assert records == before
    assert len(values) == 1
    assert values[0]["source"] == "اکمه" and values[0]["alternatives"] == ["Acme"]
    assert values[0]["evidence"]["kind"] == "explicit_catalog_alias"
    assert values[0]["evidence"]["brand_ids"] == ["independent", "same"]
    assert values == suggest([], [], declared=list(reversed(records)))
    changed = suggest(
        [], [], declared=[{"id": "independent", "name": "Other", "aliases": ["اکمه"]}]
    )
    assert changed[0]["id"] != values[0]["id"]


def test_ambiguous_and_conflicting_candidates_abstain():
    records = [
        {"id": "one", "name": "First", "aliases": ["مشترک"]},
        {"id": "two", "name": "Second", "aliases": ["مشترک"]},
    ]
    assert suggest([], [], declared=records) == []
    for unsafe in ("A15", "مشترک"):
        conflicting = [{"id": "one", "name": unsafe, "aliases": ["مشترک"]}, records[1]]
        assert suggest([], [], declared=conflicting) == []
        assert suggest([], [], declared=list(reversed(conflicting))) == []
    assert (
        suggest(
            [],
            [{"id": "existing", "source": "acme", "alternatives": ["اکمه"]}],
            declared=[{"id": "one", "name": "Acme", "aliases": ["اکمه"]}],
        )
        == []
    )


def test_negative_preview_mode_preserves_constraints_and_reports_sample_limit():
    request = AliasPreview.model_validate(
        {
            "compilation_id": "active",
            "q": "shared A15",
            "mode": "negative",
            "rule": {"id": "reviewed", "source": "مشترک", "alternatives": ["shared"]},
            "protected_identifiers": [{"field": "identifier", "value": "A15"}],
            "filters": [{"field": "brand", "operator": "equals", "value": "brand"}],
        }
    )
    assert request.search_request().protected_identifiers == request.protected_identifiers
    page = {"item_total": 0, "items": []}
    result = diagnostics(
        request, {"applied_rule_ids": [], "expanded_queries": []}, {"before": page, "after": page}
    )
    assert result["candidate_applied"] is False and result["negative_check"] == "unchanged"
    assert result["protected_identifiers"] == [{"field": "identifier", "value": "A15"}]
    assert result["preserved_filter_count"] == 1
    assert "not every matching product" in result["warnings"][-1]
    changed = diagnostics(
        request,
        {"applied_rule_ids": ["reviewed"], "expanded_queries": ["shared"]},
        {"before": page, "after": {"item_total": 1, "items": []}},
    )
    assert changed["negative_check"] == "changed"
    with pytest.raises(ValidationError):
        AliasPreview.model_validate({**request.model_dump(), "mode": "ignore_constraints"})


@pytest.mark.parametrize(
    "source,target,identity",
    [
        ("new phrase", "leaf", "new"),
        ("leaf", "first", "new"),
        ("FIRST", "leaf", "new"),
        ("new phrase", "A15", "new"),
        ("new phrase", "leaf", "old"),
        ("new phrase", "new phrase", "new"),
    ],
)
def test_candidate_queue_validation_agrees_with_publication_rules(source, target, identity):
    rules = [
        {"id": "old", "source": "first", "alternatives": ["second"]},
        {"id": "next", "source": "second", "alternatives": ["leaf"]},
    ]
    candidate = {"id": identity, "source": source, "alternatives": [target]}
    try:
        compile_aliases([QueryAliasRule.model_validate(value) for value in [*rules, candidate]])
        expected = True
    except (AcceptanceError, ValidationError):
        expected = False
    assert checker(rules)(candidate) is expected


def test_candidate_queue_respects_complete_policy_byte_limit():
    rules = [
        {
            "id": "old_" + str(index),
            "source": "source" + chr(97 + index // 26) + chr(97 + index % 26),
            "alternatives": ["target" + "a" * 94 + chr(97 + index // 26) + chr(97 + index % 26)],
            "review_reference": "x" * 128,
        }
        for index in range(200)
    ]
    compile_aliases([QueryAliasRule.model_validate(value) for value in rules])
    candidate = {
        "id": "next",
        "source": "ف" * 128,
        "alternatives": ["ق" * 128, "ک" * 128],
        "review_reference": "x" * 128,
    }
    compile_aliases([QueryAliasRule.model_validate(candidate)])
    with pytest.raises(AcceptanceError):
        compile_aliases([QueryAliasRule.model_validate(value) for value in [*rules, candidate]])
    assert checker(rules)(candidate) is False
