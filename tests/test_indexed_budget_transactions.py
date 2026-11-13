"""Admission shares authoritative control transactions and cleans failed commits."""

import os

import pytest
from sqlalchemy import event, text
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_profile_search import populated
from test_projection import projection as projection

from search_platform.infrastructure.opensearch import EngineFailure

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def leases(f):
    with f["admin"].connect() as c:
        return c.execute(
            text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
            {"t": f["tenants"][0]},
        ).scalar_one()


def request(f, kind="profile"):
    headers = {"Authorization": "Bearer " + f["tokens"][0]}
    if kind == "lexical":
        return f["client"].get("/v1/search", params={"q": "shared"}, headers=headers)
    return f["client"].post("/v1/search", json={"q": "shared", "size": 1}, headers=headers)


@pytest.mark.parametrize("kind", ["profile", "lexical"])
def test_success_authenticates_once_and_never_holds_sql_during_engine_io(
    indexing, monkeypatch, kind
):
    f = indexing
    populated(f)
    f["client"].app.state.settings.search_indexed_enabled = True
    runtime = f["client"].app.state.engine
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    original = f["client"].app.state.search_engine.request
    first_engine_call = True

    def checked(*args, **kwargs):
        nonlocal first_engine_call
        assert runtime.pool.checkedout() == 0
        if first_engine_call:
            # Shared admission-policy lock must not cover plan/artifact/cursor
            # SQL, which would serialize unrelated tenants behind that work.
            assert "acquire_indexed_budget" in statements[-1]
            first_engine_call = False
        return original(*args, **kwargs)

    monkeypatch.setattr(f["client"].app.state.search_engine, "request", checked)
    event.listen(runtime, "before_cursor_execute", capture)
    try:
        response = request(f, kind)
        assert response.status_code == 200, response.text
        assert sum("authenticate_source_context" in s for s in statements) == 1
        assert sum("acquire_indexed_budget" in s for s in statements) == 1
        assert sum("finalize_indexed_request" in s for s in statements) == 1
        assert leases(f) == 0
    finally:
        event.remove(runtime, "before_cursor_execute", capture)
        f["client"].app.state.settings.search_indexed_enabled = False


@pytest.mark.parametrize("kind", ["profile", "lexical"])
def test_engine_failure_releases_committed_admission_without_skipping_authorization(
    indexing, monkeypatch, kind
):
    f = indexing
    populated(f)
    f["client"].app.state.settings.search_indexed_enabled = True

    def unavailable(*args, **kwargs):
        raise EngineFailure("ENGINE_UNAVAILABLE")

    monkeypatch.setattr(f["client"].app.state.search_engine, "request", unavailable)
    try:
        assert request(f, kind).status_code == 503
        assert leases(f) == 0
    finally:
        f["client"].app.state.settings.search_indexed_enabled = False


def test_final_control_commit_failure_rolls_back_cursor_and_fallback_releases_budget(indexing):
    f = indexing
    populated(f)
    f["client"].app.state.settings.search_indexed_enabled = True
    runtime = f["client"].app.state.engine
    state = {"release": 0, "failed": False}

    def observe(conn, cursor, statement, parameters, context, executemany):
        if (
            "platform.release_search_budget" in statement
            or "platform.finalize_indexed_request" in statement
        ):
            state["release"] += 1

    def fail_commit(conn):
        if state["release"] == 1 and not state["failed"]:
            state["failed"] = True
            raise RuntimeError("injected final control commit failure")

    event.listen(runtime, "before_cursor_execute", observe)
    event.listen(runtime, "commit", fail_commit)
    try:
        with pytest.raises(RuntimeError, match="injected final control commit failure"):
            request(f)
        assert state["failed"] and state["release"] == 2
        assert leases(f) == 0
        with f["admin"].connect() as c:
            assert (
                c.execute(
                    text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"),
                    {"t": f["tenants"][0]},
                ).scalar_one()
                == 0
            )
    finally:
        event.remove(runtime, "before_cursor_execute", observe)
        event.remove(runtime, "commit", fail_commit)
        f["client"].app.state.settings.search_indexed_enabled = False


def test_empty_lexical_search_still_consumes_rate_budget_and_releases_in_one_transaction(setup):
    f = setup
    f["client"].app.state.settings.search_indexed_enabled = True
    runtime = f["client"].app.state.engine
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    event.listen(runtime, "before_cursor_execute", capture)
    try:
        response = request(f, "lexical")
        assert response.status_code == 200 and response.json()["items"] == []
        assert sum("authenticate_source_context" in s for s in statements) == 1
        assert sum("acquire_indexed_budget" in s for s in statements) == 1
        assert sum("release_search_budget" in s for s in statements) == 1
        assert leases(f) == 0
    finally:
        event.remove(runtime, "before_cursor_execute", capture)
        f["client"].app.state.settings.search_indexed_enabled = False
