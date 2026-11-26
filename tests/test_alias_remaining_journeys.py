"""Explicit catalog evidence, persisted review and customer negative checks."""

import os

import pytest
from test_acceptance import setup as setup
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_indexing import indexing as indexing
from test_projection import projection as projection
from test_rich_catalog import send, visible
from test_search_tuning_journeys import PREFIX, RULE, _generation, _status

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def test_catalog_alias_candidates_survive_dismiss_refresh_and_reopen(contextual_fixture):
    f = contextual_fixture
    created = send(
        f, "brand", "acme", payload={"type": "brand", "name": "Acme", "aliases": ["اکمه", "A15"]}
    )
    assert created.status_code == 202, created.text
    visible(f, "brand", "acme", created.json())
    status = _status(f)
    suggestion = next(value for value in status["suggestions"] if value["source"] == "اکمه")
    assert suggestion["evidence"]["kind"] == "explicit_catalog_alias"
    assert suggestion["evidence"]["brand_ids"] == ["acme"]
    assert all(value["source"] != "A15" for value in status["suggestions"])
    body = {
        "compilation_id": status["active_compilation_id"],
        "suggestion_id": suggestion["id"],
        "decision": "dismissed",
    }
    dismissed = call(f, PREFIX + "/suggestions/decision", body)
    assert dismissed.status_code == 200, dismissed.text
    fresh = _status(f)
    assert suggestion not in fresh["suggestions"] and suggestion in fresh["dismissed_suggestions"]
    reopened = call(f, PREFIX + "/suggestions/decision", {**body, "decision": "pending"})
    assert reopened.status_code == 200, reopened.text
    assert suggestion in _status(f)["suggestions"]


def test_negative_examples_report_unchanged_or_changed_without_approval(contextual_fixture):
    f = contextual_fixture
    payload = {
        "compilation_id": _generation(f),
        "q": "shared",
        "rule": RULE,
        "mode": "negative",
        "protected_identifiers": [{"field": "identifier", "value": "a"}],
    }
    negative = call(f, PREFIX + "/preview", payload)
    assert negative.status_code == 200, negative.text
    value = negative.json()
    assert value["before"] == value["after"]
    assert value["diagnostics"]["candidate_applied"] is False
    assert value["diagnostics"]["negative_check"] == "unchanged"
    assert value["diagnostics"]["protected_identifiers"] == payload["protected_identifiers"]
    changed = call(f, PREFIX + "/preview", {**payload, "q": "مشترک", "protected_identifiers": []})
    assert changed.status_code == 200, changed.text
    assert changed.json()["diagnostics"]["candidate_applied"] is True
    assert changed.json()["diagnostics"]["negative_check"] == "changed"
    rejected = call(f, PREFIX + "/preview", {**payload, "mode": "positive"})
    assert rejected.status_code == 422, rejected.text
    assert _status(f)["rules"] == []
