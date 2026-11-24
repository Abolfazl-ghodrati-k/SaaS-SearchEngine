"""Real customer tuning APIs preserve policy CAS, serving fences and wallet state."""

import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_customer_accounts import customer_env as customer_env
from test_indexing import indexing as indexing
from test_projection import projection as projection
from test_protected_customer_billing import TOPUP, _financial_state, _post
from test_protected_customer_billing import protected_customer as protected_customer
from test_rich_profile_search import rich

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)
PREFIX = "/v1/search-tuning/aliases"
RULE = {"id": "reviewed", "source": "مشترک", "alternatives": ["shared"]}


def _status(f, token=None):
    result = f["client"].get(
        PREFIX, headers={"Authorization": "Bearer " + (token or f["tokens"][0])}
    )
    assert result.status_code == 200, result.text
    return result.json()


def _generation(f):
    with f["admin"].connect() as connection:
        return connection.execute(
            text(
                "SELECT compilation_id FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
            ),
            {"tenant": f["tenants"][0]},
        ).scalar_one()


def _private_state(f, tenant=None):
    with f["admin"].connect() as connection:
        parameters = {"tenant": tenant or f["tenants"][0]}
        return {
            "rows": connection.execute(
                text(
                    "SELECT to_jsonb(r)::text FROM platform.contextual_facet_policy_revision r WHERE tenant_id=:tenant ORDER BY compilation_id,revision"
                ),
                parameters,
            ).all(),
            "head": connection.execute(
                text(
                    "SELECT to_jsonb(h)::text FROM platform.contextual_facet_policy_head h WHERE tenant_id=:tenant"
                ),
                parameters,
            ).all(),
            "sessions": connection.execute(
                text(
                    "SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:tenant"
                ),
                parameters,
            ).scalar_one(),
            "leases": connection.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:tenant"),
                parameters,
            ).scalar_one(),
            "billed": connection.execute(
                text("SELECT count(*) FROM platform.billed_search WHERE tenant_id=:tenant"),
                parameters,
            ).scalar_one(),
            "ledger": connection.execute(
                text(
                    "SELECT count(*),COALESCE(sum(amount),0) FROM platform.wallet_transaction WHERE tenant_id=:tenant"
                ),
                parameters,
            ).one(),
        }


def test_missing_generation_is_readable_but_configuration_requires_ownership(setup):
    f = setup
    assert f["client"].get(PREFIX).status_code == 401
    status = _status(f)
    assert status["status"] == "not_ready" and status["readiness"]["ready"] is False
    assert "no_active_generation" in status["readiness"]["gaps"]
    assert status["active_compilation_id"] is None and status["rules"] == []
    rejected = call(
        f, PREFIX + "/prepare", {"publication_id": "missing", "compilation_id": "foreign"}
    )
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "SEARCH_CONFIGURATION_CHANGED"


def test_prepare_publish_replay_and_concurrent_cas(indexing, monkeypatch):
    f = indexing
    rich(f, monkeypatch)
    monkeypatch.setattr(f["client"].app.state.settings, "search_indexed_enabled", True)
    compilation = _generation(f)
    initial = _status(f)
    assert initial["status"] == "not_ready"
    assert "contextual_policy_required" in initial["readiness"]["gaps"]
    preparation = {
        "publication_id": "prepare",
        "compilation_id": compilation,
        "expected_head_revision": None,
    }
    first = call(f, PREFIX + "/prepare", preparation)
    assert first.status_code == 200, first.text
    assert first.json()["policy_revision"] == 1 and first.json()["rules"] == []
    assert call(f, PREFIX + "/prepare", preparation).content == first.content
    assert _status(f)["status"] == "ready"
    conflict = call(f, PREFIX + "/prepare", {**preparation, "publication_id": "prepare-again"})
    assert conflict.status_code == 409
    publication = {
        "publication_id": "review",
        "compilation_id": compilation,
        "expected_head_revision": 1,
        "rules": [RULE],
    }
    approved = call(f, PREFIX + "/revisions", publication)
    assert approved.status_code == 200, approved.text
    assert approved.json()["policy_revision"] == 2
    assert call(f, PREFIX + "/revisions", publication).content == approved.content
    changed = deepcopy(publication)
    changed["rules"][0]["alternatives"] = ["other"]
    rejected = call(f, PREFIX + "/revisions", changed)
    assert (
        rejected.status_code == 409 and rejected.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    )
    rejected = call(f, PREFIX + "/revisions", {**publication, "publication_id": "stale"})
    assert (
        rejected.status_code == 409
        and rejected.json()["error"]["code"] == "CONTEXTUAL_POLICY_HEAD_CONFLICT"
    )
    rejected = call(
        f,
        PREFIX + "/revisions",
        {
            **publication,
            "compilation_id": "other-compilation",
            "publication_id": "wrong",
            "expected_head_revision": 2,
        },
    )
    assert (
        rejected.status_code == 409
        and rejected.json()["error"]["code"] == "SEARCH_CONFIGURATION_CHANGED"
    )
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(
                lambda i: call(
                    f,
                    PREFIX + "/revisions",
                    {
                        **publication,
                        "publication_id": "race-" + str(i),
                        "expected_head_revision": 2,
                        "rules": [{**RULE, "alternatives": ["shared" if i else "other"]}],
                    },
                ),
                range(2),
            )
        )
    assert sorted(response.status_code for response in results) == [200, 409]
    assert _status(f)["policy_revision"] == 3
    foreign = _status(f, f["tokens"][1])
    assert foreign["active_compilation_id"] is None and foreign["rules"] == []


def test_preview_uses_same_pit_clamped_size_and_current_policy_without_publication(
    contextual_fixture, monkeypatch
):
    f = contextual_fixture
    compilation = _generation(f)
    adapter = f["client"].app.state.search_engine
    engine = f["client"].app.state.engine
    original = adapter.request
    operations = []

    def observed(method, path, **kwargs):
        assert engine.pool.checkedout() == 0
        operations.append((method, path, deepcopy(kwargs.get("json"))))
        return original(method, path, **kwargs)

    monkeypatch.setattr(adapter, "request", observed)
    payload = {"compilation_id": compilation, "q": "مشترک", "rule": RULE}
    before = _private_state(f)
    comparison = call(f, PREFIX + "/preview", payload)
    assert comparison.status_code == 200, comparison.text
    value = comparison.json()
    assert value["before"] == {"item_total": 0, "items": []}
    assert value["after"]["item_total"] == 2
    assert {item["item_id"] for item in value["after"]["items"]} == {"a", "b"}
    assert value["policy_revision"] == 1 and value["applied_rule_ids"] == ["reviewed"]
    assert all(
        key not in value for key in ("context", "next_cursor", "pit_id", "queries", "tenant_id")
    )
    searches = [body for method, path, body in operations if path == "/_search"]
    assert len(searches) == 2
    assert searches[0]["pit"] == searches[1]["pit"]
    assert searches[0]["size"] == searches[1]["size"] == 4
    assert (
        len(
            [
                1
                for method, path, _ in operations
                if method == "POST" and path.endswith("/_search/point_in_time")
            ]
        )
        == 1
    )
    assert (
        len(
            [
                1
                for method, path, _ in operations
                if method == "DELETE" and path == "/_search/point_in_time"
            ]
        )
        == 1
    )
    assert _private_state(f) == before
    assert _status(f)["rules"] == []
    published = call(
        f,
        PREFIX + "/revisions",
        {
            "publication_id": "current",
            "compilation_id": compilation,
            "expected_head_revision": 1,
            "rules": [RULE],
        },
    )
    assert published.status_code == 200, published.text
    active = _private_state(f)
    comparison = call(
        f, PREFIX + "/preview", {**payload, "rule": {**RULE, "alternatives": ["other"]}}
    )
    assert comparison.status_code == 200, comparison.text
    assert comparison.json()["before"]["item_total"] == 2
    assert comparison.json()["after"]["item_total"] == 1
    assert comparison.json()["after"]["items"][0]["item_id"] == "shared"
    assert comparison.json()["policy_revision"] == 2
    assert _private_state(f) == active
    assert _status(f)["rules"] == [RULE]
    operations.clear()
    mismatch = call(f, PREFIX + "/preview", {**payload, "compilation_id": "foreign"})
    assert (
        mismatch.status_code == 409
        and mismatch.json()["error"]["code"] == "SEARCH_CONFIGURATION_CHANGED"
    )
    assert operations == []
    for changes in ({"q": "phone\x00"}, {"category_scopes": ["x", "x"]}):
        malformed = call(f, PREFIX + "/preview", {**payload, **changes})
        assert malformed.status_code == 400, malformed.text
    assert operations == []


def test_customer_preview_has_no_wallet_debit_or_persisted_search(protected_customer):
    env = protected_customer
    account = env["account"]
    tenant = account["account"]["tenant_id"]
    with env["admin"].connect() as connection:
        compilation = connection.execute(
            text(
                "SELECT compilation_id FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
            ),
            {"tenant": tenant},
        ).scalar_one()
    before = _private_state(env, tenant)
    assert _financial_state(env, account) == TOPUP
    payload = {
        "compilation_id": compilation,
        "q": "واژه تازه",
        "rule": {"id": "reviewed", "source": "واژه تازه", "alternatives": ["ordinary title"]},
    }
    response = _post(env, account, PREFIX + "/preview", payload)
    assert response.status_code == 200, response.text
    assert response.json()["before"]["item_total"] == 0
    assert response.json()["after"]["item_total"] == 3
    assert "x-search-cost-rial" not in response.headers
    assert "x-billing-operation-id" not in response.headers
    assert _private_state(env, tenant) == before
    assert _financial_state(env, account) == TOPUP


def test_free_preview_quota_is_shared_and_enforced_atomically(contextual_fixture):
    f = contextual_fixture
    payload = {"compilation_id": _generation(f), "q": "مشترک", "rule": RULE}
    first = call(f, PREFIX + "/preview", payload)
    assert first.status_code == 200, first.text
    with f["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.alias_preview_quota SET comparisons=19 WHERE tenant_id=:tenant"),
            {"tenant": f["tenants"][0]},
        )
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: call(f, PREFIX + "/preview", payload), range(2)))
    assert sorted(response.status_code for response in results) == [200, 429]
    limited = next(response for response in results if response.status_code == 429)
    assert limited.json()["error"]["code"] == "ALIAS_PREVIEW_LIMIT"
    with f["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.alias_preview_quota SET window_start=clock_timestamp()-interval '1 hour' WHERE tenant_id=:tenant"
            ),
            {"tenant": f["tenants"][0]},
        )
    reset = call(f, PREFIX + "/preview", payload)
    assert reset.status_code == 200, reset.text
