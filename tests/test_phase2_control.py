"""Live authority boundaries and reduced exchanges for the indexed hot path."""

import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import event, text
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_profile_search import populated, search
from test_profile_search import transitioning_profile as transitioning_profile
from test_projection import projection as projection

from search_platform.infrastructure.local_provision import issue_token

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


@pytest.fixture
def indexed_fixture(indexing):
    populated(indexing)
    settings = indexing["client"].app.state.settings
    settings.search_indexed_enabled = True
    try:
        yield indexing
    finally:
        settings.search_indexed_enabled = False


def release(f, cursor, index=0):
    return f["client"].post(
        "/v1/search/cursors/release",
        json={"cursor": cursor},
        headers={"Authorization": "Bearer " + f["tokens"][index]},
    )


def test_statement_counts_pages_replay_release_and_no_engine_overlap(indexed_fixture, monkeypatch):
    f = indexed_fixture
    runtime = f["client"].app.state.engine
    statements = []
    original = f["client"].app.state.search_engine.request

    def checked(*args, **kwargs):
        assert runtime.pool.checkedout() == 0
        return original(*args, **kwargs)

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    monkeypatch.setattr(f["client"].app.state.search_engine, "request", checked)
    event.listen(runtime, "before_cursor_execute", capture)
    try:
        # The HTTP route adds four statements for source authentication and
        # billing ownership before preparing the indexed request.
        for size in (4, 1):
            statements.clear()
            response = search(f, {"q": "shared", "size": size})
            assert response.status_code == 200, response.text
            assert len(statements) == 8, statements
            assert sum("customer_billed_tenant()" in s for s in statements) == 1
        cursor = response.json()["next_cursor"]
        request = {"q": "shared", "size": 1, "cursor": cursor}
        for _ in range(2):
            statements.clear()
            response = search(f, request)
            assert response.status_code == 200, response.text
            assert len(statements) == 9, statements
            assert sum("authenticate_source_context" in s for s in statements) == 1
            assert not any("canonical_item" in s or "candidate_proof" in s for s in statements)
        statements.clear()
        last = search(f, {**request, "cursor": response.json()["next_cursor"]})
        assert last.status_code == 200 and last.json()["next_cursor"] is None
        assert len(statements) == 9
        for _ in range(2):
            statements.clear()
            assert release(f, cursor).status_code == 204
            assert len(statements) == 2
    finally:
        event.remove(runtime, "before_cursor_execute", capture)


@pytest.mark.parametrize(
    "change,status",
    [
        ("revoke", 200),
        ("credential", 200),
        ("suppression", 409),
        ("policy", 200),
        ("generation", 200),
    ],
)
@pytest.mark.parametrize("kind", ["profile", "lexical"])
def test_accepted_requests_finish_except_for_emergency_suppression(
    indexed_fixture, monkeypatch, change, status, kind
):
    f = indexed_fixture
    original = f["client"].app.state.search_engine.request
    changed = False
    queries = {
        "revoke": "UPDATE platform.source_registration SET active=false WHERE tenant_id=:t AND source_id='source'",
        "credential": "UPDATE platform.source_registration SET credential_version=credential_version+1 WHERE tenant_id=:t AND source_id='source'",
        "suppression": "INSERT INTO platform.indexed_search_security VALUES(:t,ARRAY['a'])",
        "policy": "INSERT INTO platform.source_search_policy VALUES(:t,'source',false,'phase2',clock_timestamp())",
        "generation": "UPDATE platform.search_generation SET state='retained',version=version+1,retained_at=clock_timestamp() WHERE tenant_id=:t AND state='active'",
    }

    def mutate(*args, **kwargs):
        nonlocal changed
        assert f["client"].app.state.engine.pool.checkedout() == 0
        result = original(*args, **kwargs)
        if not changed:
            changed = True
            with f["admin"].begin() as c:
                c.execute(text(queries[change]), {"t": f["tenants"][0]})
        return result

    monkeypatch.setattr(f["client"].app.state.search_engine, "request", mutate)
    if kind == "profile":
        response = search(f, {"q": "shared", "size": 1})
    else:
        response = f["client"].get(
            "/v1/search",
            params={"q": "shared"},
            headers={"Authorization": "Bearer " + f["tokens"][0]},
        )
    assert changed and response.status_code == status, response.text
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
    if change in ("revoke", "credential", "policy"):

        def forbidden(*args, **kwargs):
            if args[0] == "DELETE":
                return original(*args, **kwargs)
            pytest.fail("New request with revoked access reached the engine")

        monkeypatch.setattr(f["client"].app.state.search_engine, "request", forbidden)
        expected = 403 if change == "policy" else 401
        assert search(f, {"q": "shared", "size": 1}).status_code == expected
        if kind == "profile":
            assert (
                search(
                    f, {"q": "shared", "size": 1, "cursor": response.json()["next_cursor"]}
                ).status_code
                == expected
            )
            assert release(f, response.json()["next_cursor"]).status_code == (
                204 if change == "policy" else 401
            )


def test_cursor_quota_is_serialized_and_counts_revoked_credentials(indexed_fixture):
    f = indexed_fixture
    settings = f["client"].app.state.settings
    settings.search_cursor_limit = 2
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda _: search(f, {"q": "shared", "size": 1}), range(6)))
    assert sorted(r.status_code for r in responses) == [200, 200, 429, 429, 429, 429]
    cursors = [r.json()["next_cursor"] for r in responses if r.status_code == 200]
    assert release(f, cursors[0], index=1).status_code == 204
    assert search(f, {"q": "shared", "size": 1}).status_code == 429
    with f["admin"].begin() as c:
        source = c.execute(
            text(
                "UPDATE platform.source_registration SET credential_version=credential_version+1 WHERE tenant_id=:t AND source_id='source' RETURNING principal_id,credential_version"
            ),
            {"t": f["tenants"][0]},
        ).one()
    f["tokens"][0] = issue_token(f["settings"], f["tenants"][0], "source", *source)
    assert search(f, {"q": "shared", "size": 1}).status_code == 429
    assert (
        release(f, cursors[0]).status_code == 204
    )  # another credential cannot delete the old owner
    assert search(f, {"q": "shared", "size": 1}).status_code == 429


def test_fixed_expiry_cleanup_and_warm_corruption(indexed_fixture):
    f = indexed_fixture
    first = search(f, {"q": "shared", "size": 1})
    cursor = first.json()["next_cursor"]
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.indexed_search_session SET created_at=clock_timestamp()-interval '100 seconds',expires_at=clock_timestamp()-interval '1 second' WHERE tenant_id=:t"
            ),
            {"t": f["tenants"][0]},
        )
    assert search(f, {"q": "shared", "size": 1, "cursor": cursor}).status_code == 410
    assert search(f, {"q": "shared", "size": 1}).status_code == 200
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 1
        )
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.lexical_registry_compilation SET compiled_artifact=jsonb_set(compiled_artifact,'{search_contract,fields,0,boost}','99') WHERE tenant_id=:t"
            ),
            {"t": f["tenants"][0]},
        )
    response = search(f, {"q": "shared", "size": 1})
    assert response.status_code == 500, response.text


def test_cursor_helper_privileges_and_volatile_snapshot_contract(indexed_fixture):
    f = indexed_fixture
    with f["admin"].connect() as c:
        row = c.execute(
            text(
                "SELECT prosecdef,provolatile,proconfig,has_function_privilege('search_worker',oid,'EXECUTE') FROM pg_proc WHERE proname='persist_indexed_cursor'"
            )
        ).one()
        assert row == (False, "v", ["search_path=pg_catalog, pg_temp"], False)
        assert c.execute(
            text(
                "SELECT bool_and(relrowsecurity AND relforcerowsecurity) FROM pg_class WHERE relname IN ('indexed_search_session','indexed_search_group','indexed_search_boundary')"
            )
        ).scalar_one()


def test_slow_request_capture_has_no_query_credentials_or_cursor_payload(indexed_fixture):
    import json

    f = indexed_fixture
    f["client"].app.state.settings.search_slow_request_ms = 1
    response = search(f, {"q": "shared", "size": 1})
    assert response.status_code == 200, response.text
    events = f["client"].app.state.slow_requests.snapshot()
    assert events and events[-1]["operation"] == "search"
    assert len(events[-1]["sql"]) == 8
    assert events[-1]["phases"]["connection_hold_count"] == 3
    assert events[-1]["phases"].get("opensearch_with_connection_count", 0) == 0
    serialized = json.dumps(events)
    for secret in (
        f["tokens"][0],
        f["tenants"][0],
        response.json()["next_cursor"],
        "shared",
        "pit_id",
    ):
        assert secret not in serialized
    assert all(event["backend_pid"] for event in events[-1]["sql"])


def test_indexed_activation_and_rollback_use_fresh_bindings(transitioning_profile):
    from test_profile_search import test_incremental_rebuild_configuration_boundary_and_rollback

    f = transitioning_profile
    f["client"].app.state.settings.search_indexed_enabled = True
    try:
        test_incremental_rebuild_configuration_boundary_and_rollback(f, 0.1)
    finally:
        f["client"].app.state.settings.search_indexed_enabled = False


def test_lost_final_commit_ack_closes_pit_and_releases_budget(indexed_fixture, monkeypatch):
    from search_platform.infrastructure.database import DeadlineConnection
    from search_platform.search.expiry import expire_sessions

    f = indexed_fixture
    runtime = f["client"].app.state.engine
    original_commit = DeadlineConnection.commit
    original_request = f["client"].app.state.search_engine.request
    state = {"arm": False, "failed": False, "closes": 0}

    def observe(conn, cursor, statement, parameters, context, executemany):
        if "release_search_budget" in statement or "finalize_indexed_request" in statement:
            state["arm"] = True

    def uncertain_commit(connection):
        original_commit(connection)
        if state["arm"] and not state["failed"]:
            state["failed"] = True
            raise RuntimeError("lost final commit acknowledgement")

    def checked(method, path, **kwargs):
        assert runtime.pool.checkedout() == 0
        if method == "DELETE" and path == "/_search/point_in_time":
            state["closes"] += 1
        return original_request(method, path, **kwargs)

    monkeypatch.setattr(DeadlineConnection, "commit", uncertain_commit)
    monkeypatch.setattr(f["client"].app.state.search_engine, "request", checked)
    event.listen(runtime, "after_cursor_execute", observe)
    try:
        with pytest.raises(RuntimeError, match="lost final commit acknowledgement"):
            search(f, {"q": "shared", "size": 1})
        assert state["failed"] and state["closes"] == 1
        with f["admin"].begin() as c:
            assert (
                c.execute(
                    text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                    {"t": f["tenants"][0]},
                ).scalar_one()
                == 0
            )
            # As before, an uncertain committed session remains bounded by fixed
            # expiry even though its unreturned PIT has been closed immediately.
            assert (
                c.execute(
                    text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"),
                    {"t": f["tenants"][0]},
                ).scalar_one()
                == 1
            )
            c.execute(
                text(
                    "UPDATE platform.indexed_search_session SET created_at=clock_timestamp()-interval '100 seconds',expires_at=clock_timestamp()-interval '1 second' WHERE tenant_id=:t"
                ),
                {"t": f["tenants"][0]},
            )
        assert (
            expire_sessions(f["worker"], f["client"].app.state.search_engine, f["tenants"][0]) == 1
        )
        assert state["closes"] == 2  # closing an already-closed PIT is harmless
    finally:
        event.remove(runtime, "after_cursor_execute", observe)
