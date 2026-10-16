import os

import httpx
import pytest
from generation_test_support import activate_legacy_fixture as activate
from generation_test_support import prepare_legacy_fixture as prepare
from pydantic import SecretStr
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_indexing import indexing as indexing_fixture
from test_projection import projection as projection_fixture

from search_platform.configuration.settings import Settings
from search_platform.indexing.generations import create, seed
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim as claim_visibility
from search_platform.indexing.visibility import process as process_visibility
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import claim_work, complete_work, read_snapshot
from search_platform.search.service import search
from search_platform.tenancy.authentication import verify_bearer

indexing = indexing_fixture
projection = projection_fixture
setup = setup_fixture


def materialize_active(fixture, tenant_index, item, title):
    tenant = fixture["tenants"][tenant_index]
    response = post(
        fixture,
        body(
            event_id=f"event-{item}",
            entity={"type": "item", "id": item},
            payload={"title": title},
        ),
        token=fixture["tokens"][tenant_index],
    )
    assert response.status_code == 202, response.text
    # Privileged future publish fixture: Task 5 exposes no lifecycle mutation endpoint.
    with fixture["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.canonical_item SET lifecycle='active' "
                "WHERE tenant_id=:tenant AND item_id=:item"
            ),
            {"tenant": tenant, "item": item},
        )
    work = claim_work(fixture["worker"], tenant, "search-projection")
    assert work is not None
    complete_work(fixture["worker"], work, read_snapshot(fixture["worker"], work))


def searchable_generation(fixture, tenant_index, documents):
    tenant = fixture["tenants"][tenant_index]
    for item, title in documents:
        materialize_active(fixture, tenant_index, item, title)
    generation = create(fixture["admin"], tenant)
    prepare(fixture["worker"], fixture["adapter"], tenant, generation)
    seed(fixture["worker"], tenant, generation)
    while work := claim_index(fixture["worker"], tenant, "search-indexer"):
        assert process_index(fixture["worker"], fixture["adapter"], work)
    fixture["adapter"].request("POST", f"/sp-title-v1-{generation.hex}/_refresh").raise_for_status()
    while work := claim_visibility(fixture["worker"], tenant, "search-visibility"):
        assert process_visibility(fixture["worker"], fixture["adapter"], work)
    activate(fixture["admin"], tenant, generation)
    return generation


def get(fixture, tenant_index, query="catalog"):
    return fixture["client"].get(
        "/v1/search",
        params={"q": query},
        headers={"Authorization": f"Bearer {fixture['tokens'][tenant_index]}"},
    )


def test_tenant_isolation_lexical_matching_and_public_shape(indexing):
    searchable_generation(indexing, 0, [("a-item", "Shared catalog alpha")])
    searchable_generation(indexing, 1, [("b-item", "Shared catalog beta")])
    a = get(indexing, 0)
    b = get(indexing, 1)
    assert a.status_code == b.status_code == 200
    assert a.json() == {"items": [{"item_id": "a-item", "title": "Shared catalog alpha"}]}
    assert b.json() == {"items": [{"item_id": "b-item", "title": "Shared catalog beta"}]}
    assert get(indexing, 0, "beta").json() == {"items": []}
    assert get(indexing, 1, "alpha").json() == {"items": []}


def test_deterministic_equal_score_order(indexing):
    searchable_generation(indexing, 0, [("z-item", "Equal catalog"), ("a-item", "Equal catalog")])
    assert [item["item_id"] for item in get(indexing, 0, "equal").json()["items"]] == [
        "a-item",
        "z-item",
    ]


def test_no_active_generation_is_empty_and_auth_is_required(indexing):
    materialize_active(indexing, 0, "not-active", "Hidden catalog")
    building = create(indexing["admin"], indexing["tenants"][0])
    prepare(indexing["worker"], indexing["adapter"], indexing["tenants"][0], building)
    seed(indexing["worker"], indexing["tenants"][0], building)
    assert get(indexing, 0).json() == {"items": []}
    assert indexing["client"].get("/v1/search?q=catalog").status_code == 401


def test_generation_switch_and_request_pin(indexing):
    tenant = indexing["tenants"][0]
    old = searchable_generation(indexing, 0, [("old-item", "Switch catalog")])
    materialize_active(indexing, 0, "new-item", "Switch catalog")
    new = create(indexing["admin"], tenant)
    prepare(indexing["worker"], indexing["adapter"], tenant, new)
    seed(indexing["worker"], tenant, new)
    while work := claim_index(indexing["worker"], tenant, "switch-indexer"):
        assert process_index(indexing["worker"], indexing["adapter"], work)
    for generation in (old, new):
        indexing["adapter"].request(
            "POST", f"/sp-title-v1-{generation.hex}/_refresh"
        ).raise_for_status()
    while work := claim_visibility(indexing["worker"], tenant, "switch-visible"):
        assert process_visibility(indexing["worker"], indexing["adapter"], work)
    # Keep the two concrete generations observably different for the pinning assertion.
    from search_platform.indexing.document import identity

    indexing["adapter"].request(
        "DELETE",
        f"/sp-title-v1-{old.hex}/_doc/{identity(tenant, 'new-item')}",
        params={"refresh": "true"},
    ).raise_for_status()

    claims = verify_bearer(f"Bearer {indexing['tokens'][0]}", indexing["settings"])
    pinned = search(
        indexing["runtime"],
        indexing["adapter"],
        claims,
        "switch",
        after_resolve=lambda resolved: activate(indexing["admin"], tenant, new),
    )
    assert old != new
    assert [item.item_id for item in pinned.items] == ["old-item"]
    assert {item["item_id"] for item in get(indexing, 0, "switch").json()["items"]} == {
        "new-item",
        "old-item",
    }
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT state FROM platform.search_generation WHERE generation_id=:generation"
                ),
                {"generation": old},
            ).scalar_one()
            == "retired"
        )


def test_visibility_evidence_is_required(indexing):
    tenant = indexing["tenants"][0]
    generation = searchable_generation(indexing, 0, [("visible", "Evidence catalog")])
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.canonical_item SET lifecycle='unpublished' WHERE tenant_id=:tenant"
            ),
            {"tenant": tenant},
        )
    assert get(indexing, 0).json() == {"items": []}
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.canonical_item SET lifecycle='active' WHERE tenant_id=:tenant"),
            {"tenant": tenant},
        )
        connection.execute(
            text(
                "DELETE FROM platform.visibility_progress WHERE tenant_id=:tenant "
                "AND generation_id=:generation"
            ),
            {"tenant": tenant, "generation": generation},
        )
    assert get(indexing, 0).json() == {"items": []}


def test_opensearch_outage_is_service_failure(indexing):
    searchable_generation(indexing, 0, [("outage", "Outage catalog")])
    unavailable = OpenSearch(
        Settings(
            database_url=SecretStr(os.environ["DATABASE_URL"]),
            opensearch_url="https://127.0.0.1:1",
            opensearch_password=Settings().opensearch_password,
            opensearch_verify_certs=False,
        )
    )
    original = indexing["client"].app.state.search_engine
    indexing["client"].app.state.search_engine = unavailable
    try:
        response = get(indexing, 0)
    finally:
        indexing["client"].app.state.search_engine = original
        unavailable.close()
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SEARCH_UNAVAILABLE"


@pytest.mark.parametrize(
    "corruption",
    [
        "empty",
        "missing_hits",
        "invalid_hits",
        "missing_shards",
        "invalid_failed",
        "missing_timeout",
        "invalid_hit",
    ],
)
def test_malformed_engine_response_never_becomes_empty_success(indexing, monkeypatch, corruption):
    searchable_generation(indexing, 0, [("malformed", "Malformed catalog")])
    assert get(indexing, 0).json()["items"]
    adapter = indexing["client"].app.state.search_engine
    original = adapter.request

    def corrupt_response(method, path, **kwargs):
        response = original(method, path, **kwargs)
        if path.endswith("/_search"):
            payload = response.json()
            if corruption == "empty":
                payload = {}
            elif corruption == "missing_hits":
                del payload["hits"]
            elif corruption == "invalid_hits":
                payload["hits"]["hits"] = None
            elif corruption == "missing_shards":
                del payload["_shards"]
            elif corruption == "invalid_failed":
                payload["_shards"]["failed"] = False
            elif corruption == "missing_timeout":
                del payload["timed_out"]
            else:
                payload["hits"]["hits"] = [None]
            return httpx.Response(200, json=payload)
        return response

    monkeypatch.setattr(adapter, "request", corrupt_response)
    response = get(indexing, 0)
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "SEARCH_UNAVAILABLE"
