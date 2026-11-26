"""Real lifecycle APIs preserve tenant boundaries, aliases-only restore and CAS."""

import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_indexing import indexing as indexing
from test_projection import projection as projection
from test_search_tuning_journeys import PREFIX, RULE, _generation, _status

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def _history(f, compilation, *, before=None, limit=20, token=None):
    return f["client"].get(
        PREFIX + "/history",
        params={
            "compilation_id": compilation,
            "limit": limit,
            **({"before_revision": before} if before else {}),
        },
        headers={"Authorization": "Bearer " + (token or f["tokens"][0])},
    )


def test_review_decisions_survive_requests_and_are_tenant_owned(contextual_fixture):
    f = contextual_fixture
    compilation = _generation(f)
    with f["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.catalog_brand SET name='Samsung' WHERE tenant_id=:t"),
            {"t": f["tenants"][0]},
        )
    suggestion = _status(f)["suggestions"][0]
    body = {
        "compilation_id": compilation,
        "suggestion_id": suggestion["id"],
        "decision": "dismissed",
    }
    result = call(f, PREFIX + "/suggestions/decision", body)
    assert result.status_code == 200, result.text
    assert result.json() == {"suggestion_id": suggestion["id"], "decision": "dismissed"}
    assert call(f, PREFIX + "/suggestions/decision", body).json() == result.json()
    assert suggestion["id"] in {value["id"] for value in _status(f)["dismissed_suggestions"]}
    assert suggestion["id"] not in {
        value["id"] for value in _status(f, f["tokens"][1])["dismissed_suggestions"]
    }
    foreign = call(f, PREFIX + "/suggestions/decision", body, f["tokens"][1])
    assert foreign.status_code == 409
    stale = call(f, PREFIX + "/suggestions/decision", {**body, "compilation_id": "old"})
    assert stale.status_code == 409
    restored = call(f, PREFIX + "/suggestions/decision", {**body, "decision": "pending"})
    assert restored.status_code == 200, restored.text
    assert suggestion["id"] not in {value["id"] for value in _status(f)["dismissed_suggestions"]}
    with f["admin"].connect() as connection:
        rows = connection.execute(
            text(
                "SELECT tenant_id,decision FROM platform.alias_suggestion_decision WHERE suggestion_id=:s"
            ),
            {"s": suggestion["id"]},
        ).all()
    assert rows == []  # Reopening returns to the durable default and frees review capacity.
    unknown = call(f, PREFIX + "/suggestions/decision", {**body, "suggestion_id": "unknown"})
    assert (
        unknown.status_code == 422
        and unknown.json()["error"]["code"] == "ALIAS_SUGGESTION_NOT_FOUND"
    )
    with f["admin"].begin() as connection:
        connection.execute(
            text("""INSERT INTO platform.alias_suggestion_decision
          (tenant_id,suggestion_id,compilation_id,decision,principal_id,source_id)
          SELECT :t,'seed_'||n,:c,'dismissed','test','source' FROM generate_series(1,256) n"""),
            {"t": f["tenants"][0], "c": compilation},
        )
    limited = call(f, PREFIX + "/suggestions/decision", body)
    assert limited.status_code == 409 and limited.json()["error"]["code"] == "ALIAS_DECISION_LIMIT"
    reopened = call(
        f,
        PREFIX + "/suggestions/decision",
        {**body, "suggestion_id": "seed_1", "decision": "pending"},
    )
    assert reopened.status_code == 200
    assert call(f, PREFIX + "/suggestions/decision", body).status_code == 200
    reset_body = {"compilation_id": compilation}
    assert call(f, PREFIX + "/suggestions/reset", reset_body, f["tokens"][1]).status_code == 409
    assert call(f, PREFIX + "/suggestions/reset", {"compilation_id": "old"}).status_code == 409
    reset = call(f, PREFIX + "/suggestions/reset", reset_body)
    assert reset.status_code == 200 and reset.json() == {"status": "reset", "cleared": 256}, (
        reset.text
    )
    assert _status(f)["dismissed_suggestions"] == []
    assert suggestion["id"] in {value["id"] for value in _status(f)["suggestions"]}
    repeated = call(f, PREFIX + "/suggestions/reset", reset_body)
    assert repeated.status_code == 200 and repeated.json() == {"status": "reset", "cleared": 0}


def test_restore_preserves_current_facets_replays_original_and_serializes_races(contextual_fixture):
    f = contextual_fixture
    compilation = _generation(f)
    publication = {
        "publication_id": "review",
        "compilation_id": compilation,
        "expected_head_revision": 1,
        "rules": [RULE],
    }
    approved = call(f, PREFIX + "/revisions", publication)
    assert approved.status_code == 200, approved.text
    current = deepcopy(f["contextual_candidate"])
    current.update(schema_version="1.1", revision=3, query_aliases=[])
    current["global_facets"][0]["priority"] = 9
    changed = call(
        f,
        "/v1/contextual-facet-policies/revisions",
        {"publication_id": "facet-edit", "expected_head_revision": 2, "candidate": current},
    )
    assert changed.status_code == 201, changed.text
    body = {
        "publication_id": "restore-review",
        "compilation_id": compilation,
        "expected_head_revision": 3,
        "target_revision": 2,
    }
    first = call(f, PREFIX + "/restore", body)
    assert first.status_code == 200, first.text
    assert first.json()["policy_revision"] == 4 and first.json()["rules"] == [RULE]
    with f["admin"].connect() as connection:
        restored = connection.execute(
            text(
                "SELECT bundle,restored_from_revision FROM platform.contextual_facet_policy_revision WHERE tenant_id=:t AND revision=4"
            ),
            {"t": f["tenants"][0]},
        ).one()
    assert restored.restored_from_revision == 2
    normalized = restored.bundle["normalized"]
    assert normalized["global_facets"] == changed.json()["bundle"]["normalized"]["global_facets"]
    assert normalized["default_global_facets"] == current["default_global_facets"]
    exact_generic_replay = call(
        f,
        "/v1/contextual-facet-policies/revisions",
        {
            "publication_id": body["publication_id"],
            "expected_head_revision": body["expected_head_revision"],
            "candidate": normalized,
        },
    )
    assert exact_generic_replay.status_code == 409
    assert exact_generic_replay.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    empty = call(
        f,
        PREFIX + "/restore",
        {
            **body,
            "publication_id": "restore-empty",
            "expected_head_revision": 4,
            "target_revision": 1,
        },
    )
    assert empty.status_code == 200 and empty.json()["rules"] == [], empty.text
    assert call(f, PREFIX + "/restore", body).content == first.content
    collision = call(f, PREFIX + "/restore", {**body, "target_revision": 1})
    assert (
        collision.status_code == 409 and collision.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    )
    collision = call(
        f,
        PREFIX + "/revisions",
        {**publication, "publication_id": body["publication_id"], "expected_head_revision": 3},
    )
    assert (
        collision.status_code == 409 and collision.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    )
    stale = call(f, PREFIX + "/restore", {**body, "publication_id": "stale"})
    assert (
        stale.status_code == 409
        and stale.json()["error"]["code"] == "CONTEXTUAL_POLICY_HEAD_CONFLICT"
    )
    invalid = call(
        f,
        PREFIX + "/restore",
        {
            **body,
            "publication_id": "current-target",
            "expected_head_revision": 5,
            "target_revision": 5,
        },
    )
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_ALIAS_RESTORE"
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(
                lambda target: call(
                    f,
                    PREFIX + "/restore",
                    {
                        **body,
                        "publication_id": "race-" + str(target),
                        "expected_head_revision": 5,
                        "target_revision": target,
                    },
                ),
                (1, 2),
            )
        )
    assert sorted(result.status_code for result in results) == [200, 409]
    page = _history(f, compilation, limit=2)
    assert page.status_code == 200, page.text
    assert [item["revision"] for item in page.json()["items"]] == [6, 5]
    assert [item["is_current"] for item in page.json()["items"]] == [True, False]
    assert page.json()["next_before_revision"] == 5
    next_page = _history(f, compilation, before=5, limit=2)
    assert [item["revision"] for item in next_page.json()["items"]] == [4, 3]
    assert [item["restored_from_revision"] for item in next_page.json()["items"]] == [2, None]
    assert next_page.json()["next_before_revision"] == 3
    last = _history(f, compilation, before=3, limit=2)
    assert [item["revision"] for item in last.json()["items"]] == [2, 1]
    assert last.json()["next_before_revision"] is None
    assert last.json()["items"][0]["rules"] == [RULE] and last.json()["items"][1]["rules"] == []
    assert _history(f, compilation, token=f["tokens"][1]).status_code == 404
    for limit in (0, 21):
        invalid = _history(f, compilation, limit=limit)
        assert invalid.status_code == 400, invalid.text
        assert invalid.json()["error"]["code"] == "SCHEMA_VALIDATION_FAILED"


def test_history_verifies_historical_bundles_before_returning_them(contextual_fixture):
    f = contextual_fixture
    compilation = _generation(f)
    with f["admin"].begin() as connection:
        original = connection.execute(
            text(
                "SELECT bundle FROM platform.contextual_facet_policy_revision WHERE tenant_id=:t AND revision=1"
            ),
            {"t": f["tenants"][0]},
        ).scalar_one()
        connection.execute(
            text(
                "UPDATE platform.contextual_facet_policy_revision SET bundle=jsonb_set(bundle,'{normalized,global_facets,0,priority}','9'::jsonb) WHERE tenant_id=:t AND revision=1"
            ),
            {"t": f["tenants"][0]},
        )
    try:
        result = _history(f, compilation)
        assert (
            result.status_code == 500
            and result.json()["error"]["code"] == "CONTEXTUAL_POLICY_INTEGRITY_FAILURE"
        )
    finally:
        from search_platform.indexing.document import canonical_json

        with f["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.contextual_facet_policy_revision SET bundle=CAST(:b AS jsonb) WHERE tenant_id=:t AND revision=1"
                ),
                {"t": f["tenants"][0], "b": canonical_json(original)},
            )
