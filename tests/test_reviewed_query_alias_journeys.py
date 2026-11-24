"""Real alias recall, exact identifiers, pinned pagination and prepaid billing."""

import os
from copy import deepcopy

import pytest
from sqlalchemy import event, text
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_capability_parity import converge_item
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_customer_accounts import customer_env as customer_env
from test_indexing import indexing as indexing
from test_projection import projection as projection
from test_protected_customer_billing import (
    TOPUP,
    _financial_state,
    _items,
    _paid,
    _post,
    _quote,
    _release,
    _replay,
)
from test_protected_customer_billing import protected_customer as protected_customer
from test_publication import publication, publication_body

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def _publish(f, candidate, expected, publication_id):
    response = call(
        f,
        "/v1/contextual-facet-policies/revisions",
        {
            "publication_id": publication_id,
            "expected_head_revision": expected,
            "candidate": candidate,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_alias_hits_facets_single_engine_call_and_pinned_revision(contextual_fixture, monkeypatch):
    f = contextual_fixture
    payload = {
        "q": "مشترک",
        "size": 1,
        "sort": {"field": "identifier", "direction": "asc"},
        "explore_facets": True,
    }
    baseline = call(f, "/v2/search", payload)
    assert baseline.status_code == 200, baseline.text
    assert baseline.json()["item_total"] == 0
    assert "query_interpretation" not in baseline.json()
    candidate = deepcopy(f["contextual_candidate"])
    candidate.update(
        schema_version="1.1",
        revision=2,
        query_aliases=[{"id": "reviewed_common", "source": "مشترک", "alternatives": ["shared"]}],
    )
    published = _publish(f, candidate, 1, "reviewed-alias")
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    searches = []
    statements = []

    def observed(method, path, **kwargs):
        if path == "/_search":
            searches.append(kwargs["json"])
        return original(method, path, **kwargs)

    def sql(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    monkeypatch.setattr(adapter, "request", observed)
    engine = f["client"].app.state.engine
    event.listen(engine, "before_cursor_execute", sql)
    try:
        first = call(f, "/v2/search", payload)
    finally:
        event.remove(engine, "before_cursor_execute", sql)
    assert first.status_code == 200, first.text
    assert len(searches) == 1 and len(statements) == 7
    value = first.json()
    assert [item["item_id"] for item in value["items"]] == ["a"]
    assert value["item_total"] == 2
    assert value["facets"][0]["buckets"] == [{"value": "brand", "count": 2}]
    assert value["policy"]["digest"] == published["policy_digest"]
    interpretation = {
        "original_query": "مشترک",
        "expanded_queries": ["shared"],
        "alias_rule_ids": ["reviewed_common"],
    }
    assert value["query_interpretation"] == interpretation
    assert value["next_cursor"] and value["context"]
    candidate["revision"] = 3
    candidate["query_aliases"][0]["alternatives"] = ["other"]
    _publish(f, candidate, 2, "different-alias")
    second = call(f, "/v2/search", {"cursor": value["next_cursor"]})
    assert second.status_code == 200, second.text
    assert [item["item_id"] for item in second.json()["items"]] == ["b"]
    assert second.json()["item_total"] == 2
    assert second.json()["policy"] == value["policy"]
    assert second.json()["query_interpretation"] == interpretation
    assert second.json()["facets"] == value["facets"]
    assert call(f, "/v2/search", {"cursor": value["next_cursor"]}).content == second.content
    fresh = call(f, "/v2/search", {**payload, "explore_facets": False})
    assert fresh.status_code == 200, fresh.text
    assert [item["item_id"] for item in fresh.json()["items"]] == ["shared"]
    assert fresh.json()["policy"]["revision"] == 3
    facet_cursor = value["facets"][0]["more_cursor"]
    if facet_cursor:
        more = call(f, "/v2/search/facets/more", {"cursor": facet_cursor})
        assert more.status_code == 200, more.text
        assert more.json()["policy"]["revision"] == 2
        assert more.json()["facet"]["buckets"] == []
        assert call(f, "/v2/search/facets/more", {"cursor": facet_cursor}).content == more.content
    released = call(f, "/v2/search/contexts/release", {"context": value["context"]["token"]})
    assert released.status_code == 204, released.text
    with f["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.billed_search WHERE tenant_id=:tenant"),
                {"tenant": f["tenants"][0]},
            ).scalar_one()
            == 0
        )


def test_alias_text_never_broadens_explicit_model_identifiers(contextual_fixture):
    f = contextual_fixture
    for identifier in ("A15", "A15s"):
        created = post(
            f,
            body(
                event_id="alias-model-" + identifier,
                entity={"type": "item", "id": identifier},
                payload={"title": "shared phone"},
            ),
        )
        assert created.status_code == 202, created.text
    published = publication(
        f,
        0,
        ["A15", "A15s"],
        value=publication_body(["A15", "A15s"], publication_id="alias-models"),
    )
    assert published.status_code == 202, published.text
    with f["admin"].connect() as connection:
        generation = connection.execute(
            text(
                "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
            ),
            {"tenant": f["tenants"][0]},
        ).scalar_one()
    converge_item(f, generation)
    candidate = deepcopy(f["contextual_candidate"])
    candidate.update(
        schema_version="1.1",
        revision=2,
        query_aliases=[{"id": "phone", "source": "گوشی", "alternatives": ["phone"]}],
    )
    _publish(f, candidate, 1, "model-safe-alias")
    for identifier in ("A15", "A15s"):
        result = call(
            f,
            "/v2/search",
            {
                "q": "گوشی " + identifier,
                "protected_identifiers": [{"field": "identifier", "value": identifier}],
                "size": 4,
            },
        )
        assert result.status_code == 200, result.text
        assert [item["item_id"] for item in result.json()["items"]] == [identifier]
        assert result.json()["item_total"] == 1
        assert result.json()["query_interpretation"]["expanded_queries"] == ["phone " + identifier]
    contradictory = call(
        f,
        "/v2/search",
        {
            "q": "گوشی A15",
            "protected_identifiers": [{"field": "identifier", "value": "A15"}],
            "filters": [{"field": "identifier", "operator": "equals", "value": "A15s"}],
        },
    )
    assert contradictory.status_code == 200, contradictory.text
    assert contradictory.json()["items"] == []
    assert contradictory.json()["item_total"] == 0


def test_customer_aliases_keep_request_pricing_replays_and_release_free(protected_customer):
    env = protected_customer
    account = env["account"]
    tenant = account["account"]["tenant_id"]
    with env["admin"].connect() as connection:
        head = connection.execute(
            text("""SELECT r.bundle->'normalized' FROM platform.contextual_facet_policy_revision r
              JOIN platform.contextual_facet_policy_head h USING(tenant_id,compilation_id,revision)
              WHERE r.tenant_id=:tenant"""),
            {"tenant": tenant},
        ).scalar_one()
    candidate = deepcopy(head)
    candidate.update(
        schema_version="1.1",
        revision=3,
        query_aliases=[
            {"id": "reviewed_title", "source": "واژه تازه", "alternatives": ["ordinary title"]}
        ],
    )
    published = _post(
        env,
        account,
        "/v1/contextual-facet-policies/revisions",
        {
            "publication_id": "customer-reviewed-alias",
            "expected_head_revision": 2,
            "candidate": candidate,
        },
    )
    assert published.status_code == 201, published.text
    payload = {
        "q": "واژه تازه",
        "size": 1,
        "sort": {"field": "identifier", "direction": "asc"},
        "facet_groups": [{"id": "brand"}],
        "explore_facets": True,
    }
    pricing = _quote(env, account, "/v2/search", payload)
    assert pricing["total_rial"] == 17
    first, key = _paid(env, account, "/v2/search", payload, 17)
    assert _items(first) == ["a"]
    assert first.json()["item_total"] == 3
    assert first.json()["query_interpretation"]["expanded_queries"] == ["ordinary title"]
    _replay(env, account, "/v2/search", payload, first, key)
    cursor = first.json()["next_cursor"]
    second, second_key = _paid(env, account, "/v2/search", {"cursor": cursor}, 17)
    assert _items(second) == ["b"]
    _replay(env, account, "/v2/search", {"cursor": cursor}, second, second_key)
    _release(
        env, account, "/v2/search/contexts/release", {"context": first.json()["context"]["token"]}
    )
    exact, _ = _paid(
        env,
        account,
        "/v2/search",
        {**payload, "protected_identifiers": [{"field": "sku", "value": "SKU-a"}]},
        17,
    )
    assert _items(exact) == ["a"] and exact.json()["item_total"] == 1
    if exact.json()["context"]:
        _release(
            env,
            account,
            "/v2/search/contexts/release",
            {"context": exact.json()["context"]["token"]},
        )
    assert _financial_state(env, account) == TOPUP - 17 * 3
