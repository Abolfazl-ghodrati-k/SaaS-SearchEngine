"""Live completion gates for failures, resource ownership and actual SQL bytes.

Failure injection is explicit; engine responses and successful route serialization
still use the real adapter. No timing samples or customer data are collected.
"""

import json
import os
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from time import sleep

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_indexed_compact_live import partition
from test_indexing import indexing as indexing
from test_projection import projection as projection

from search_platform.configuration.contextual_facets import digest, jsonb_bound
from search_platform.configuration.contextual_facets_store import verified
from search_platform.configuration.lexical_registry_compilation import compiled_digest
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json
from search_platform.infrastructure.database import DeadlineConnection
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.search import indexed
from search_platform.search.expiry import expire_sessions

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def evidence(name, value):
    if directory := os.environ.get("IMPL02B_EVIDENCE_DIR"):
        Path(directory, name + ".json").write_text(json.dumps(value, indent=2) + "\n")


@contextmanager
def observed(f, monkeypatch):
    engine = f["client"].app.state.engine
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    counts = {
        "sql": 0,
        "transactions": 0,
        "billing_owner_checks": 0,
        "finalizers": 0,
        "engine": [],
    }

    def sql(conn, cursor, statement, parameters, context, executemany):
        counts["sql"] += 1
        counts["billing_owner_checks"] += int(
            "SELECT platform.customer_billed_tenant()" in statement
        )
        counts["finalizers"] += int("SELECT platform.finalize_indexed_request(" in statement)

    def begin(*args):
        counts["transactions"] += 1

    def request(method, path, **kwargs):
        assert engine.pool.checkedout() == 0
        item = {"method": method, "operation": "search" if path == "/_search" else "pit"}
        counts["engine"].append(item)
        try:
            response = original(method, path, **kwargs)
            item["decoded_bytes"] = len(response.content)
            if path == "/_search":
                item["partition"] = partition(response.json())
                item["nested_within_hits"] = sum(
                    len(
                        json.dumps(
                            h.get("inner_hits", {}), ensure_ascii=False, separators=(",", ":")
                        ).encode()
                    )
                    for h in response.json().get("hits", {}).get("hits", [])
                    if "inner_hits" in h
                )
            return response
        except EngineFailure as exc:
            item["error"] = exc.code
            raise

    event.listen(engine, "before_cursor_execute", sql)
    event.listen(engine, "begin", begin)
    with monkeypatch.context() as patch:
        patch.setattr(adapter, "request", request)
        try:
            yield counts
        finally:
            event.remove(engine, "before_cursor_execute", sql)
            event.remove(engine, "begin", begin)


@pytest.mark.parametrize("grouping", ["none", "canonical_group"])
def test_live_path_counts_terminal_quota_fixed_expiry(contextual_fixture, monkeypatch, grouping):
    f = contextual_fixture
    # The HTTP route adds four SQL statements in one transaction to confirm
    # this operator-provisioned source does not belong to a billed customer.
    observations = {}
    for label, query, explore in [
        ("empty_retained", "no-match", True),
        ("terminal_retained", "shared", True),
        ("terminal_unretained", "shared", False),
    ]:
        with observed(f, monkeypatch) as counts:
            response = call(
                f,
                "/v2/search",
                {"q": query, "size": 4, "grouping": grouping, "explore_facets": explore},
            )
        assert response.status_code == 200, response.text
        result = response.json()
        assert counts["sql"] == 7 and counts["transactions"] == 3 and counts["finalizers"] == 1
        assert result["next_cursor"] is None
        assert (result["context"] is not None) == explore
        assert counts["billing_owner_checks"] == 1
        observations[label] = {**counts, "public_bytes": len(response.content)}
        if explore:
            with f["admin"].connect() as c:
                saved = c.execute(
                    text(
                        "SELECT expires_at,frozen_at FROM platform.indexed_search_session WHERE tenant_id=:t"
                    ),
                    {"t": f["tenants"][0]},
                ).one()
            assert 0 < (saved.expires_at - saved.frozen_at).total_seconds() <= 120
            # A terminal context consumes the same source quota as a hit journey.
            with monkeypatch.context() as patch:
                patch.setattr(f["client"].app.state.settings, "search_cursor_limit", 1)
                refused = call(f, "/v2/search", {"q": "shared", "size": 1})
                assert (
                    refused.status_code == 429
                    and refused.json()["error"]["code"] == "SEARCH_CURSOR_LIMIT"
                )
            assert (
                call(
                    f, "/v2/search/contexts/release", {"context": result["context"]["token"]}
                ).status_code
                == 204
            )
    first = call(
        f, "/v2/search", {"q": "shared", "size": 1, "grouping": grouping, "explore_facets": True}
    )
    assert first.status_code == 200, first.text
    r = first.json()
    with f["admin"].connect() as c:
        expiry = c.execute(
            text("SELECT expires_at FROM platform.indexed_search_session WHERE tenant_id=:t"),
            {"t": f["tenants"][0]},
        ).scalar_one()
    for label in ("continuation", "hit_replay"):
        with observed(f, monkeypatch) as counts:
            response = call(f, "/v2/search", {"cursor": r["next_cursor"]})
        assert response.status_code == 200, response.text
        assert response.json()["facets"] == r["facets"]
        assert counts["sql"] == 7
        assert counts["transactions"] == 3 and counts["finalizers"] == 1
        assert counts["billing_owner_checks"] == 1
        observations[label] = {**counts, "public_bytes": len(response.content)}
    for label in ("facet_more", "facet_replay"):
        with observed(f, monkeypatch) as counts:
            response = call(f, "/v2/search/facets/more", {"cursor": r["facets"][0]["more_cursor"]})
        assert response.status_code == 200, response.text
        assert counts["sql"] == 7 and counts["transactions"] == 3 and len(counts["engine"]) == 1
        assert counts["billing_owner_checks"] == 1
        observations[label] = {**counts, "public_bytes": len(response.content)}
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT expires_at FROM platform.indexed_search_session WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == expiry
        )
    # Owner release remains available after rollout exclusion.
    with f["admin"].begin() as c:
        c.execute(
            text(
                "INSERT INTO platform.source_search_policy(tenant_id,source_id,admitted,reason) VALUES(:t,'source',false,'test exclusion') ON CONFLICT(tenant_id,source_id) DO UPDATE SET admitted=false"
            ),
            {"t": f["tenants"][0]},
        )
    with observed(f, monkeypatch) as counts:
        response = call(f, "/v2/search/contexts/release", {"context": r["context"]["token"]})
    assert response.status_code == 204 and counts["sql"] == 2 and counts["transactions"] == 1
    assert counts["billing_owner_checks"] == 0
    observations["release_excluded"] = counts
    evidence("paths-" + grouping, observations)


@pytest.mark.parametrize(
    "mode",
    [
        "engine",
        "pit_control",
        "public",
        "snapshot",
        "malformed",
        "suppression",
        "expiry",
        "commit_failed",
        "commit_ack_lost",
        "cleanup_failed",
    ],
)
def test_live_failure_atomicity_and_calls(contextual_fixture, monkeypatch, mode):
    f = contextual_fixture
    app = f["client"].app.state
    original_request = app.search_engine.request
    original_final = indexed._finalize
    original_completion = indexed._completion
    original_commit = DeadlineConnection.commit
    armed = False
    failed = False
    searched = 0
    closed = 0

    def request(method, path, **kwargs):
        nonlocal searched, closed
        if mode == "pit_control" and method == "POST" and path.endswith("/_search/point_in_time"):
            assert kwargs["max_response_bytes"] == 32768
            raise EngineFailure("ENGINE_RESPONSE_BYTE_LIMIT")
        if method == "DELETE":
            closed += 1
        if path == "/_search":
            searched += 1
            if mode in ("engine", "cleanup_failed"):
                raise EngineFailure("ENGINE_UNAVAILABLE")
        response = original_request(method, path, **kwargs)
        if path == "/_search":
            if mode == "public":
                # Change only the post-engine guard, exercising real route serialization.
                monkeypatch.setattr(app.settings, "search_batch_bytes", 128)
            if mode == "snapshot":
                monkeypatch.setattr(app.settings, "search_aggregate_bytes", 1)
            if mode == "malformed":
                payload = response.json()
                payload["aggregations"]["g0"]["window"]["buckets"] = [
                    {"key": {"value": True}, "doc_count": 1}
                ]
                return httpx.Response(200, json=payload)
        return response

    def finalize(engine, budget, result):
        if mode == "suppression":
            with f["admin"].begin() as c:
                c.execute(
                    text(
                        "INSERT INTO platform.indexed_search_security(tenant_id,suppressed_items) VALUES(:t,ARRAY['a']) ON CONFLICT(tenant_id) DO UPDATE SET suppressed_items=excluded.suppressed_items"
                    ),
                    {"t": f["tenants"][0]},
                )
        if mode == "expiry":
            sleep(1.1)  # Fixed-expiry correctness, not a measured latency sample.
        return original_final(engine, budget, result)

    def sql(conn, cursor, statement, parameters, context, executemany):
        nonlocal armed
        if "SELECT platform.finalize_indexed_request(" in statement:
            armed = True

    def commit(connection):
        nonlocal failed
        if armed and not failed and mode in ("commit_failed", "commit_ack_lost"):
            failed = True
            if mode == "commit_ack_lost":
                original_commit(connection)
            raise RuntimeError("injected final commit failure")
        return original_commit(connection)

    @contextmanager
    def completion(engine, lease=None):
        if mode == "cleanup_failed" and lease is not None:
            raise RuntimeError("injected cleanup outage")
        with original_completion(engine, lease) as c:
            yield c

    monkeypatch.setattr(app.search_engine, "request", request)
    monkeypatch.setattr(indexed, "_finalize", finalize)
    monkeypatch.setattr(indexed, "_completion", completion)
    monkeypatch.setattr(DeadlineConnection, "commit", commit)
    if mode == "expiry":
        monkeypatch.setattr(app.settings, "search_cursor_seconds", 1)
    event.listen(app.engine, "after_cursor_execute", sql)
    try:
        with observed(f, monkeypatch) as counts:
            if mode.startswith("commit_"):
                with pytest.raises(RuntimeError, match="injected final commit failure"):
                    call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
                status = "injected_commit_failure"
            else:
                response = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
                expected = (
                    422
                    if mode in ("public", "snapshot", "pit_control")
                    else 409
                    if mode == "suppression"
                    else 410
                    if mode == "expiry"
                    else 503
                )
                assert response.status_code == expected, response.text
                status = response.json()["error"]["code"]
                if mode == "pit_control":
                    assert response.json()["error"]["details"] == {
                        "stage": "engine_decoded",
                        "limit": 32768,
                    }
                assert not response.json()["error"]["retryable"] if expected in (410, 422) else True
        assert searched == (0 if mode == "pit_control" else 1)
        assert closed == (0 if mode == "pit_control" else 1)
        with f["admin"].connect() as c:
            p = {"t": f["tenants"][0]}
            sessions = c.execute(
                text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"), p
            ).scalar_one()
            leases = c.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"), p
            ).scalar_one()
            assert sessions == int(mode == "commit_ack_lost")
            assert leases == int(mode == "cleanup_failed")
            if leases:
                assert c.execute(
                    text(
                        "SELECT bool_and(expires_at<=clock_timestamp()+interval '300 seconds') FROM platform.search_request_lease WHERE tenant_id=:t"
                    ),
                    p,
                ).scalar_one()
        if mode == "commit_ack_lost":
            with f["admin"].begin() as c:
                c.execute(
                    text(
                        "UPDATE platform.indexed_search_session SET created_at=clock_timestamp()-interval '100 seconds',expires_at=clock_timestamp()-interval '1 second' WHERE tenant_id=:t"
                    ),
                    {"t": f["tenants"][0]},
                )
            assert expire_sessions(f["worker"], app.search_engine, f["tenants"][0]) == 1
        evidence(
            "failure-" + mode,
            {
                **counts,
                "outcome": status,
                "injection": mode,
                "remaining_sessions": sessions,
                "remaining_leases": leases,
            },
        )
    finally:
        event.remove(app.engine, "after_cursor_execute", sql)


def test_actual_sql_jsonb_session_policy_and_operation_boundaries(contextual_fixture, monkeypatch):
    f = contextual_fixture
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    measurements = []
    # The byte checks are tested separately from the semantic compiler, inside
    # rolled-back admin savepoints on this task's disposable rows only.
    with f["admin"].begin() as c:
        for table, column, maximum in [
            ("indexed_search_session", "contextual_request", 16384),
            ("indexed_search_session", "contextual_policy_binding", 8192),
            ("indexed_search_session", "facet_snapshot", 65536),
            ("contextual_facet_policy_revision", "bundle", 262144),
        ]:
            original = c.execute(
                text(f"SELECT {column} FROM platform.{table} WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            for delta in (-1, 0, 1):
                value = {**original, "byte_probe": ""}
                empty = c.execute(
                    text("SELECT octet_length(CAST(:v AS jsonb)::text)"),
                    {"v": canonical_json(value)},
                ).scalar_one()
                value["byte_probe"] = "x" * (maximum - empty + delta)
                actual = c.execute(
                    text("SELECT octet_length(CAST(:v AS jsonb)::text)"),
                    {"v": canonical_json(value)},
                ).scalar_one()
                assert actual == maximum + delta and jsonb_bound(value) >= actual
                savepoint = c.begin_nested()
                try:
                    if delta == 1:
                        with pytest.raises(DBAPIError):
                            c.execute(
                                text(
                                    f"UPDATE platform.{table} SET {column}=CAST(:v AS jsonb) WHERE tenant_id=:t"
                                ),
                                {"t": f["tenants"][0], "v": canonical_json(value)},
                            )
                    else:
                        c.execute(
                            text(
                                f"UPDATE platform.{table} SET {column}=CAST(:v AS jsonb) WHERE tenant_id=:t"
                            ),
                            {"t": f["tenants"][0], "v": canonical_json(value)},
                        )
                finally:
                    savepoint.rollback()
                measurements.append(
                    {
                        "field": column,
                        "limit": maximum,
                        "actual_jsonb": actual,
                        "conservative": jsonb_bound(value),
                        "accepted": delta <= 0,
                    }
                )
        for value in [{"x": '😀é\\"' * 100}, {"x": "\t\n\r" * 100}]:
            actual = c.execute(
                text("SELECT octet_length(CAST(:v AS jsonb)::text)"), {"v": canonical_json(value)}
            ).scalar_one()
            assert jsonb_bound(value) >= actual
            measurements.append(
                {
                    "field": "escaped_jsonb",
                    "actual_jsonb": actual,
                    "conservative": jsonb_bound(value),
                }
            )
    original_finalize = indexed._finalize

    def finalize(engine, budget, result):
        with f["admin"].begin() as c:
            original = c.execute(
                text(
                    "SELECT indexed_operation FROM platform.search_request_lease WHERE token=:token"
                ),
                {"token": budget["lease"]},
            ).scalar_one()
            for delta in (-1, 0, 1):
                operation = {**original, "byte_probe": ""}
                empty = c.execute(
                    text("SELECT octet_length(CAST(:v AS jsonb)::text)"),
                    {"v": canonical_json(operation)},
                ).scalar_one()
                operation["byte_probe"] = "x" * (1048576 - empty + delta)
                sp = c.begin_nested()
                try:
                    if delta > 0:
                        with pytest.raises(DBAPIError):
                            c.execute(
                                text(
                                    "UPDATE platform.search_request_lease SET indexed_operation=CAST(:v AS jsonb) WHERE token=:token"
                                ),
                                {"v": canonical_json(operation), "token": budget["lease"]},
                            )
                    else:
                        c.execute(
                            text(
                                "UPDATE platform.search_request_lease SET indexed_operation=CAST(:v AS jsonb) WHERE token=:token"
                            ),
                            {"v": canonical_json(operation), "token": budget["lease"]},
                        )
                finally:
                    sp.rollback()
                measurements.append(
                    {
                        "field": "lease_operation",
                        "actual_jsonb": 1048576 + delta,
                        "limit": 1048576,
                        "accepted": delta <= 0,
                    }
                )
            measurements.append(
                {
                    "field": "finalizer_result",
                    "serialized": len(canonical_json(result).encode()),
                    "actual_jsonb": c.execute(
                        text("SELECT octet_length(CAST(:v AS jsonb)::text)"),
                        {"v": canonical_json(result)},
                    ).scalar_one(),
                }
            )
        return original_finalize(engine, budget, result)

    monkeypatch.setattr(indexed, "_finalize", finalize)
    response = call(f, "/v2/search", {"cursor": first.json()["next_cursor"]})
    assert response.status_code == 200, response.text
    evidence("sql-byte-boundaries", measurements)


def test_policy_read_binds_actual_compilation_and_detects_corruption(contextual_fixture):
    from search_platform.configuration.lexical_registry_compilation_store import _response

    f = contextual_fixture
    with f["admin"].connect() as c:
        row = dict(
            c.execute(
                text("SELECT * FROM platform.contextual_facet_policy_revision WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            )
            .mappings()
            .one()
        )
        compilation = (
            c.execute(
                text(
                    "SELECT * FROM platform.lexical_registry_compilation WHERE tenant_id=:t AND compilation_id=:id"
                ),
                {"t": f["tenants"][0], "id": row["compilation_id"]},
            )
            .mappings()
            .one()
        )
    artifact = _response(compilation).compiled_artifact
    assert row["compiled_semantic_digest"] == compiled_digest(artifact)
    assert verified(row, artifact) == row["bundle"]
    forged = deepcopy(row)
    forged["compiled_semantic_digest"] = "sha256:" + "0" * 64
    forged["bundle"]["normalized"]["compiled_semantic_digest"] = forged["compiled_semantic_digest"]
    forged["policy_digest"] = digest(forged["bundle"])
    with pytest.raises(AcceptanceError) as exc:
        verified(forged, artifact)
    assert exc.value.error.code == "CONTEXTUAL_POLICY_INTEGRITY_FAILURE"


def test_failed_continuation_keeps_original_pit_and_boundary(contextual_fixture, monkeypatch):
    f = contextual_fixture
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    r = first.json()
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    closes = []

    def unavailable(method, path, **kwargs):
        if method == "DELETE":
            closes.append(True)
        if path == "/_search":
            raise EngineFailure("ENGINE_UNAVAILABLE")
        return original(method, path, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(adapter, "request", unavailable)
        for path, cursor in [
            ("/v2/search", r["next_cursor"]),
            ("/v2/search/facets/more", r["facets"][0]["more_cursor"]),
        ]:
            assert call(f, path, {"cursor": cursor}).status_code == 503
        assert not closes
    assert call(f, "/v2/search", {"cursor": r["next_cursor"]}).status_code == 200
    assert (
        call(f, "/v2/search/facets/more", {"cursor": r["facets"][0]["more_cursor"]}).status_code
        == 200
    )
