"""Durable exact facets stay inside the existing owned fixed-expiry PIT session."""

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_phase2_control import indexed_fixture as indexed_fixture
from test_profile_search import search
from test_projection import projection as projection

from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import (
    FacetBucket,
    FacetMetadata,
    ProfileSearchRequest,
)
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.search import indexed


def config(**changes):
    return Settings(
        database_url="postgresql+psycopg://unused", auth_signing_key="x" * 32, **changes
    )


def test_snapshot_roundtrip_sparse_empty_nested_and_independent_mutable_models():
    values = {"brand": [FacetBucket(value="a", count=3)], "seller": []}
    metadata = {name: FacetMetadata(scope="indexed_pit_matches", complete=True) for name in values}
    saved = indexed._facet_snapshot(values, metadata, config())
    request = ProfileSearchRequest(q="shared", facets=list(values))
    restored = indexed._restore_facets(saved, request, config())
    assert restored == (values, metadata)
    restored[0]["brand"][0].count = 99
    assert indexed._restore_facets(saved, request, config())[0] == values


def test_oversize_snapshot_falls_back_without_weakening_exact_aggregation_budget():
    values = {"brand": [FacetBucket(value="x" * 40000, count=1)]}
    metadata = {"brand": FacetMetadata(scope="indexed_pit_matches", complete=False)}
    assert indexed._facet_snapshot(values, metadata, config()) is None
    assert (
        indexed._facet_snapshot({}, {}, config().model_copy(update={"search_aggregate_bytes": 1}))
        is None
    )


@pytest.mark.parametrize("corruption", ["missing", "names", "negative", "scope", "extra", "large"])
def test_corrupt_saved_facets_fail_closed(corruption):
    saved = {
        "values": {"brand": [{"value": "a", "count": 2}]},
        "metadata": {
            "brand": FacetMetadata(scope="indexed_pit_matches", complete=True).model_dump()
        },
    }
    if corruption == "missing":
        saved.pop("metadata")
    elif corruption == "names":
        saved["values"] = {}
    elif corruption == "negative":
        saved["values"]["brand"][0]["count"] = -1
    elif corruption == "scope":
        saved["metadata"]["brand"]["scope"] = "canonical_verified_pit_matches"
    elif corruption == "large":
        saved["values"]["brand"][0]["value"] = "x" * 65536
    else:
        saved["extra"] = True
    with pytest.raises(EngineFailure, match="ENGINE_CURSOR_FACETS_INVALID"):
        indexed._restore_facets(saved, ProfileSearchRequest(q="shared", facets=["brand"]), config())


def test_live_pages_replay_terminal_release_and_fresh_worker_reuse(indexed_fixture, monkeypatch):
    f = indexed_fixture
    runtime = f["client"].app.state
    original = runtime.search_engine.request
    calls = []

    def capture(method, path, **kwargs):
        assert runtime.engine.pool.checkedout() == 0
        calls.append((method, path, kwargs.get("json", {})))
        return original(method, path, **kwargs)

    monkeypatch.setattr(runtime.search_engine, "request", capture)
    query = {"q": "shared", "facets": ["identifier"], "size": 1}
    first = search(f, query)
    assert first.status_code == 200, first.text
    first = first.json()
    assert any("aggs" in body for _, _, body in calls)
    cursor = first["next_cursor"]
    with f["admin"].connect() as c:
        saved, expiry = c.execute(
            text(
                "SELECT facet_snapshot,expires_at FROM platform.indexed_search_session WHERE token_hash=:h"
            ),
            {"h": indexed.decode(cursor, runtime.settings)[0]},
        ).one()
        assert saved["values"] == first["facets"]
    runtime.engine.dispose()  # New connections and adapter, no process-local cache dependency.
    calls.clear()
    second = search(f, {**query, "cursor": cursor})
    assert second.status_code == 200, second.text
    assert second.json()["facets"] == first["facets"]
    assert second.json()["facet_metadata"] == first["facet_metadata"]
    assert search(f, {**query, "cursor": cursor}).json() == second.json()
    final = search(f, {**query, "cursor": second.json()["next_cursor"]})
    assert final.status_code == 200 and final.json()["next_cursor"] is None
    assert final.json()["facets"] == first["facets"]
    assert not any("aggs" in body for _, _, body in calls)
    assert search(f, {**query, "cursor": cursor}, token=f["other"]).status_code == 400
    assert search(f, {**query, "q": "other", "cursor": cursor}).status_code == 400
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT expires_at FROM platform.indexed_search_session WHERE token_hash=:h"),
                {"h": indexed.decode(cursor, runtime.settings)[0]},
            ).scalar_one()
            == expiry
        )
    assert (
        f["client"]
        .post(
            "/v1/search/cursors/release",
            json={"cursor": cursor},
            headers={"Authorization": "Bearer " + f["tokens"][0]},
        )
        .status_code
        == 204
    )
    assert search(f, {**query, "cursor": cursor}).status_code == 400


def test_legacy_or_oversize_cursor_recomputes_exact_facets(indexed_fixture, monkeypatch):
    f = indexed_fixture
    calls = []
    original = indexed._facets

    def enumerate_facets(*args):
        calls.append(True)
        return original(*args)

    monkeypatch.setattr(indexed, "_facet_snapshot", lambda *args: None)
    monkeypatch.setattr(indexed, "_facets", enumerate_facets)
    query = {"q": "shared", "facets": ["identifier"], "size": 1}
    first = search(f, query)
    assert first.status_code == 200, first.text
    continuation = search(f, {**query, "cursor": first.json()["next_cursor"]})
    assert continuation.status_code == 200, continuation.text
    assert len(calls) == 2
    assert continuation.json()["facets"] == first.json()["facets"]
    assert continuation.json()["facet_metadata"] == first.json()["facet_metadata"]


@pytest.mark.parametrize(
    "change,status", [("revoke", 200), ("suppression", 409), ("credential", 200)]
)
def test_saved_facets_preserve_suppression_and_admitted_completion(
    indexed_fixture, monkeypatch, change, status
):
    f = indexed_fixture
    query = {"q": "shared", "facets": ["identifier"], "size": 1}
    first = search(f, query)
    assert first.status_code == 200, first.text
    statements = {
        "revoke": "UPDATE platform.source_registration SET active=false WHERE tenant_id=:t AND source_id='source'",
        "credential": "UPDATE platform.source_registration SET credential_version=credential_version+1 WHERE tenant_id=:t AND source_id='source'",
        "suppression": "INSERT INTO platform.indexed_search_security VALUES(:t,ARRAY['a'])",
    }
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    changed = False

    def mutate(*args, **kwargs):
        nonlocal changed
        response = original(*args, **kwargs)
        if not changed:
            changed = True
            assert f["client"].app.state.engine.pool.checkedout() == 0
            with f["admin"].begin() as c:
                c.execute(text(statements[change]), {"t": f["tenants"][0]})
        return response

    monkeypatch.setattr(adapter, "request", mutate)
    assert search(f, {**query, "cursor": first.json()["next_cursor"]}).status_code == status


def test_oversize_snapshot_never_dumps_models_or_serializes_json(monkeypatch):
    values = {"brand": [FacetBucket(value="x" * 40000, count=1)]}
    metadata = {"brand": FacetMetadata(scope="indexed_pit_matches", complete=False)}

    def unexpected(*args, **kwargs):
        raise AssertionError("oversize response must be rejected before cache allocation")

    monkeypatch.setattr(indexed, "canonical_json", unexpected)
    monkeypatch.setattr(FacetBucket, "model_dump", unexpected)
    monkeypatch.setattr(FacetMetadata, "model_dump", unexpected)
    assert indexed._facet_snapshot(values, metadata, config()) is None


@pytest.mark.parametrize("value", ['"\\\n' * 100, "😀" * 100, "فارسی" * 100])
def test_snapshot_bound_covers_json_escaping_and_utf8(value):
    values = {"brand": [FacetBucket(value=value, count=2)]}
    metadata = {"brand": FacetMetadata(scope="indexed_pit_matches", complete=True)}
    saved = indexed._facet_snapshot(values, metadata, config())
    assert saved is not None
    assert indexed._restore_facets(
        saved, ProfileSearchRequest(q="shared", facets=["brand"]), config()
    ) == (values, metadata)
