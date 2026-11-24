"""Bounded lifecycle bodies reject forged scope and invalid restore preconditions."""

import pytest
from pydantic import ValidationError

from search_platform.contracts.search_tuning import (
    AliasRestore,
    SuggestionDecision,
    SuggestionReset,
)


@pytest.mark.parametrize(
    "changes",
    [
        {"suggestion_id": "x" * 65},
        {"suggestion_id": "catalog-unsafe"},
        {"suggestion_id": ""},
        {"suggestion_id": "catalog_\x00"},
        {"decision": "approved"},
        {"decision": True},
        {"tenant_id": "forged"},
        {"compilation_id": ""},
    ],
)
def test_suggestion_decision_has_bounded_stable_identity_and_no_tenant_selector(changes):
    with pytest.raises(ValidationError):
        SuggestionDecision.model_validate(
            {
                "compilation_id": "active",
                "suggestion_id": "catalog_123",
                "decision": "dismissed",
                **changes,
            }
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"expected_head_revision": None},
        {"expected_head_revision": 0},
        {"expected_head_revision": True},
        {"target_revision": 0},
        {"target_revision": "2"},
        {"target_revision": 9223372036854775808},
        {"rules": []},
        {"tenant_id": "forged"},
    ],
)
def test_restore_requires_numeric_revision_preconditions_and_cannot_replace_policy(changes):
    with pytest.raises(ValidationError):
        AliasRestore.model_validate(
            {
                "publication_id": "restore",
                "compilation_id": "active",
                "expected_head_revision": 3,
                "target_revision": 1,
                **changes,
            }
        )


def test_valid_lifecycle_bodies_keep_compilation_and_target_binding():
    restore = AliasRestore(
        publication_id="retry", compilation_id="active", expected_head_revision=3, target_revision=1
    )
    assert restore.target_revision == 1 and restore.expected_head_revision == 3
    for decision in ("dismissed", "pending"):
        assert (
            SuggestionDecision(
                compilation_id="active", suggestion_id="catalog_123", decision=decision
            ).decision
            == decision
        )


def test_reset_is_bound_to_compilation_and_cannot_select_a_tenant_or_suggestion():
    assert SuggestionReset(compilation_id="active").compilation_id == "active"
    for changes in ({"compilation_id": ""}, {"tenant_id": "other"}, {"suggestion_id": "one"}):
        with pytest.raises(ValidationError):
            SuggestionReset.model_validate({"compilation_id": "active", **changes})
