"""Customer tuning contracts and catalog suggestions are safe before any I/O."""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from search_platform.configuration.alias_suggestions import suggest
from search_platform.configuration.query_aliases import compile_aliases
from search_platform.configuration.search_tuning_state import ActiveConfiguration
from search_platform.contracts.contextual_facets import QueryAliasRule
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.search_tuning import AliasPreparation, AliasPreview, AliasPublication


def preview(**changes):
    value = {
        "compilation_id": "active",
        "q": "گوشی سامسونگ A15",
        "rule": {"id": "brand", "source": "سامسونگ", "alternatives": ["Samsung"]},
    }
    value.update(changes)
    return value


@pytest.mark.parametrize(
    "changes",
    [
        {"q": "phone\x00"},
        {"q": "\ud800"},
        {"q": ""},
        {"q": "x" * 257},
        {"q": True},
        {"category_scopes": ["phones", "phones"]},
        {
            "protected_identifiers": [
                {"field": "sku", "value": "one"},
                {"field": "sku", "value": "two"},
            ]
        },
        {"protected_identifiers": [{"field": "sku", "value": "\x00"}]},
        {"protected_identifiers": [{"field": "sku", "value": 123}]},
        {"tenant_id": "forged"},
        {"size": 100},
        {"cursor": "private-cursor"},
        {"rule": {"id": "brand-invalid", "source": "سامسونگ", "alternatives": ["Samsung"]}},
        {
            "rule": {
                "id": "brand",
                "source": "سامسونگ",
                "alternatives": ["Samsung"],
                "approved": True,
            }
        },
    ],
)
def test_malformed_preview_is_rejected_during_body_validation(changes):
    with pytest.raises(ValidationError):
        AliasPreview.model_validate(preview(**changes))


def test_valid_preview_retains_exact_selectors_and_omits_pagination_controls():
    request = AliasPreview.model_validate(
        preview(
            protected_identifiers=[{"field": "sku", "value": "  SKU-A15/۰۰۱  "}],
            filters=[{"field": "brand", "operator": "equals", "value": "brand-samsung"}],
        )
    )
    original = request.search_request()
    assert original.q == "گوشی سامسونگ A15"
    assert original.protected_identifiers[0].value == "  SKU-A15/۰۰۱  "
    assert original.filters[0].value == "brand-samsung"
    assert original.facet_groups == [] and original.explore_facets is False
    assert original.grouping == "none"


@pytest.mark.parametrize(
    "changes",
    [
        {"expected_head_revision": 0},
        {"expected_head_revision": True},
        {"tenant_id": "forged"},
        {"rules": [preview()["rule"]] * 257},
        {"compilation_id": ""},
    ],
)
def test_publication_contract_is_bounded_and_tenant_owned(changes):
    value = {
        "publication_id": "review",
        "compilation_id": "active",
        "expected_head_revision": 1,
        "rules": [],
    }
    with pytest.raises(ValidationError):
        AliasPublication.model_validate({**value, **changes})


def test_preparation_requires_empty_initial_head_and_no_implicit_rules():
    prepared = AliasPreparation(publication_id="prepare", compilation_id="active")
    assert prepared.expected_head_revision is None
    for changes in ({"expected_head_revision": 1}, {"rules": []}):
        with pytest.raises(ValidationError):
            AliasPreparation.model_validate({**prepared.model_dump(), **changes})


def test_catalog_candidates_have_valid_publishable_ids_and_do_not_activate_rules():
    brands = ["Samsung", "APPLE", "شیائومی", "LG", "Unknown independent brand"]
    rules = [{"id": "existing", "source": "هواوی", "alternatives": ["Huawei"]}]
    original_brands, original_rules = deepcopy(brands), deepcopy(rules)
    candidates = suggest(brands, rules)
    assert brands == original_brands and rules == original_rules
    assert candidates == suggest(list(reversed(brands)), rules)
    assert {candidate["source"] for candidate in candidates} == {
        "سامسونگ",
        "اپل",
        "Xiaomi",
        "ال جی",
    }
    assert len({candidate["id"] for candidate in candidates}) == len(candidates)
    for candidate in candidates:
        rule = QueryAliasRule.model_validate(
            {key: value for key, value in candidate.items() if key != "evidence"}
        )
        assert compile_aliases([rule])
        assert candidate["evidence"]["kind"] == "catalog"
        assert candidate["evidence"]["item_ids"] == []
        assert "review" in candidate["evidence"]["note"].lower()
    assert suggest(["Unknown independent brand"], []) == []
    assert (
        suggest(["Samsung"], [{"id": "approved", "source": "سامسونگ", "alternatives": ["Samsung"]}])
        == []
    )


def test_readiness_requires_an_active_managed_policy_and_admitted_traffic():
    missing = ActiveConfiguration(None, [], None, None, None, None)
    assert "no_active_generation" in missing.gaps()
    legacy = ActiveConfiguration(
        {"generation_plan_id": None, "compilation_id": "active"}, [], None, False, None, None
    )
    assert set(legacy.gaps(False)) == {
        "indexed_serving_disabled",
        "managed_generation_required",
        "contextual_policy_required",
        "traffic_not_admitted",
    }
    with pytest.raises(AcceptanceError) as error:
        legacy.require("different")
    assert error.value.error.code == "SEARCH_CONFIGURATION_CHANGED"
    with pytest.raises(AcceptanceError) as error:
        legacy.require("active")
    assert error.value.error.code == "CONTEXTUAL_FACETS_UNAVAILABLE"
