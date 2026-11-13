"""Real engine/control checks for generation pin transfer and accepted ownership."""

import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_generation_retirement import request_retirement
from test_indexing import indexing as indexing
from test_phase2_control import indexed_fixture as indexed_fixture
from test_phase2_control import release
from test_plan_generation_activation import take_activation
from test_profile_search import populated, replacement_profile, search
from test_profile_search import transitioning_profile as transitioning_profile
from test_projection import projection as projection

from search_platform.indexing import plan_activation
from search_platform.infrastructure.database import build_engine
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


@pytest.mark.parametrize("continuation", [False, True])
def test_activation_in_engine_io_and_retirement_wait_for_request_then_session(
    transitioning_profile, monkeypatch, continuation
):
    f = transitioning_profile
    settings = f["client"].app.state.settings
    settings.search_indexed_enabled = True
    try:
        old = populated(f)
        new, request_activation = replacement_profile(f, old, 0.1)
        request_activation()
        request = {"q": "shared", "size": 1, "facets": ["identifier"]}
        first = search(f, request) if continuation else None
        if first is not None:
            assert first.status_code == 200, first.text
            request["cursor"] = first.json()["next_cursor"]
        adapter = f["client"].app.state.search_engine
        original = adapter.request
        changed = False
        queries = []

        def activate(method, path, **options):
            nonlocal changed
            assert f["client"].app.state.engine.pool.checkedout() == 0
            if method == "POST" and path == "/_search":
                queries.append(options["json"])
            response = original(method, path, **options)
            if not changed:
                changed = True
                with f["admin"].connect() as c:
                    assert (
                        c.execute(
                            text("""SELECT count(*) FROM platform.search_request_lease
                      WHERE tenant_id=:t AND generation_id=:g AND expires_at>clock_timestamp()"""),
                            {"t": f["tenants"][0], "g": old["generation_id"]},
                        ).scalar_one()
                        == 1
                    )
                    assert c.execute(
                        text("""SELECT count(*) FROM platform.indexed_search_session
                      WHERE tenant_id=:t"""),
                        {"t": f["tenants"][0]},
                    ).scalar_one() == int(continuation)
                assert (
                    plan_activation.process(f["worker"], f["adapter"], take_activation(f))
                    == "active"
                )
                blocked, _ = request_retirement(f, old["generation_id"])
                assert blocked.status_code == 409, blocked.text
                assert blocked.json()["error"]["code"] == "GENERATION_SEARCH_PINNED"
            return response

        monkeypatch.setattr(adapter, "request", activate)
        response = search(f, request)
        assert changed and response.status_code == 200, response.text
        assert response.json()["generation_id"] == old["generation_id"]
        assert request_retirement(f, old["generation_id"])[0].status_code == 409
        # A fresh pool (no request-local artifact/session cache) continues the old journey.
        from search_platform.contracts.profile_search import ProfileSearchRequest
        from search_platform.search.indexed import run

        fresh = build_engine(settings)
        claims = verify_bearer("Bearer " + f["tokens"][0], settings)
        cursor = response.json()["next_cursor"]
        try:
            resumed = run(
                fresh,
                adapter,
                settings,
                claims,
                ProfileSearchRequest(**{**request, "cursor": cursor}),
            )
            assert resumed.generation_id == old["generation_id"]
        finally:
            fresh.dispose()
        new_response = search(f, {"q": "shared", "size": 1})
        assert new_response.status_code == 200, new_response.text
        assert new_response.json()["generation_id"] == new["generation_id"]
        assert release(f, cursor).status_code == 204
        assert request_retirement(f, old["generation_id"])[0].status_code == 201
        assert release(f, new_response.json()["next_cursor"]).status_code == 204
        assert queries  # PIT queries were exercised before and after activation.
    finally:
        settings.search_indexed_enabled = False


def test_completion_capability_restores_only_accepted_owner_and_forced_rls(indexing):
    f = indexing
    target = populated(f)
    settings = f["client"].app.state.settings
    claims = verify_bearer("Bearer " + f["tokens"][0], settings)
    foreign = verify_bearer("Bearer " + f["other"], settings)
    runtime = f["runtime"]
    original_flag = settings.search_indexed_enabled
    settings.search_indexed_enabled = True
    try:
        owned = search(f, {"q": "shared", "size": 1})
        other = search(f, {"q": "shared", "size": 1}, token=f["other"])
        assert owned.status_code == other.status_code == 200
    finally:
        settings.search_indexed_enabled = original_flag
    with authenticated_transaction(runtime, claims, compact=True) as (c, _):
        lease = c.execute(
            text("""SELECT platform.acquire_indexed_budget(CAST(:g AS uuid),
                  '{"kind":"lexical","suppressed":[],"binding":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}'::jsonb)"""),
            {"g": target["generation_id"]},
        ).scalar_one()
    try:
        with f["admin"].begin() as c:
            c.execute(
                text(
                    "UPDATE platform.source_registration SET active=false WHERE tenant_id=:t AND source_id='source'"
                ),
                {"t": claims.tenant_id},
            )
        with authenticated_transaction(runtime, foreign, compact=True) as (c, _):
            assert (
                c.execute(
                    text("SELECT platform.resume_indexed_request(:lease)"), {"lease": uuid4()}
                ).scalar_one()
                is False
            )
            assert (
                c.execute(text("SELECT current_setting('app.source_id')")).scalar_one()
                == foreign.source_id
            )
            assert (
                c.execute(
                    text("SELECT platform.resume_indexed_request(:lease)"), {"lease": lease}
                ).scalar_one()
                is True
            )
            assert (
                c.execute(text("SELECT current_setting('app.source_id')")).scalar_one()
                == claims.source_id
            )
            assert c.execute(
                text("SELECT array_agg(DISTINCT source_id) FROM platform.indexed_search_session")
            ).scalar_one() == [claims.source_id]
            with pytest.raises(DBAPIError), c.begin_nested():
                c.execute(
                    text("DELETE FROM platform.search_request_lease WHERE token=:lease"),
                    {"lease": lease},
                )
            assert c.execute(text("SELECT current_user")).scalar_one() == "search_app"
            assert (
                c.execute(
                    text("SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname=current_user")
                ).scalar_one()
                is False
            )
            c.execute(text("SELECT platform.release_search_budget(:lease)"), {"lease": lease})
        with runtime.begin() as c:
            assert (
                c.execute(
                    text("SELECT platform.resume_indexed_request(:lease)"), {"lease": lease}
                ).scalar_one()
                is False
            )
    finally:
        with f["admin"].begin() as c:
            c.execute(
                text("DELETE FROM platform.search_request_lease WHERE token=:lease"),
                {"lease": lease},
            )


def test_abandoned_request_pin_expires_and_retirement_becomes_possible(transitioning_profile):
    f = transitioning_profile
    old = populated(f)
    _, activate = replacement_profile(f, old, 0.1)
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        lease = c.execute(
            text("""SELECT platform.acquire_indexed_budget(CAST(:g AS uuid),
                  '{"kind":"lexical","suppressed":[],"binding":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}'::jsonb)"""),
            {"g": old["generation_id"]},
        ).scalar_one()
    try:
        activate()
        assert plan_activation.process(f["worker"], f["adapter"], take_activation(f)) == "active"
        response, _ = request_retirement(f, old["generation_id"])
        assert response.status_code == 409, response.text
        # Simulate the existing five-minute recovery bound without sleeping.
        with f["admin"].begin() as c:
            c.execute(
                text(
                    "UPDATE platform.search_request_lease SET expires_at=clock_timestamp()-interval '1 second' WHERE token=:lease"
                ),
                {"lease": lease},
            )
        with f["runtime"].begin() as c:
            assert (
                c.execute(
                    text("SELECT platform.resume_indexed_request(:lease)"), {"lease": lease}
                ).scalar_one()
                is False
            )
        assert request_retirement(f, old["generation_id"])[0].status_code == 201
    finally:
        with f["admin"].begin() as c:
            c.execute(
                text("DELETE FROM platform.search_request_lease WHERE token=:lease"),
                {"lease": lease},
            )


@pytest.mark.parametrize("continuation", [False, True])
def test_finalizer_rejects_capability_and_session_substitution(
    indexed_fixture, monkeypatch, continuation
):
    f = indexed_fixture
    runtime = f["client"].app.state.engine
    claims = verify_bearer("Bearer " + f["other"], f["settings"])
    request = {"q": "shared", "size": 1}
    if continuation:
        request["cursor"] = search(f, request).json()["next_cursor"]
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    tested = False

    def inspect(method, path, **options):
        nonlocal tested
        response = original(method, path, **options)
        if tested or method == "DELETE":
            return response
        tested = True
        assert runtime.pool.checkedout() == 0
        with f["admin"].connect() as c:
            lease, operation = c.execute(
                text("""SELECT token,indexed_operation
              FROM platform.search_request_lease WHERE tenant_id=:t AND source_id='source'"""),
                {"t": f["tenants"][0]},
            ).one()
        from search_platform.indexing.document import canonical_json

        with authenticated_transaction(runtime, claims, compact=True) as (c, _):
            foreign = c.execute(
                text("""SELECT platform.acquire_indexed_budget(NULL,
              CAST(:operation AS jsonb))"""),
                {
                    "operation": canonical_json(
                        {"kind": "lexical", "binding": "foreign" * 8, "suppressed": []}
                    )
                },
            ).scalar_one()
        try:
            with runtime.begin() as c:
                assert (
                    c.execute(
                        text("SELECT platform.finalize_indexed_request(:lease,:binding,NULL)"),
                        {"lease": foreign, "binding": operation["binding"]},
                    ).scalar_one()
                    == "capability_invalid"
                )
                assert (
                    c.execute(
                        text("SELECT platform.finalize_indexed_request(:lease,:binding,NULL)"),
                        {"lease": uuid4(), "binding": operation["binding"]},
                    ).scalar_one()
                    == "capability_invalid"
                )
            result = {
                "pit": "substituted-pit",
                "more": True,
                "boundary": ["different"],
                "groups": None,
                "item_total": None,
                "group_total": None,
                "facets": None,
            }
            if not continuation:
                result["token"] = "f" * 64
            with runtime.begin() as c:
                assert c.execute(
                    text("""SELECT platform.finalize_indexed_request(
                  :lease,:binding,CAST(:result AS jsonb))"""),
                    {
                        "lease": lease,
                        "binding": operation["binding"],
                        "result": canonical_json(result),
                    },
                ).scalar_one() == ("cursor_invalid" if continuation else "operation_invalid")
            with f["admin"].connect() as c:
                assert (
                    c.execute(
                        text(
                            "SELECT count(*) FROM platform.search_request_lease WHERE token=:lease"
                        ),
                        {"lease": lease},
                    ).scalar_one()
                    == 1
                )
                assert c.execute(
                    text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"),
                    {"t": f["tenants"][0]},
                ).scalar_one() == int(continuation)
        finally:
            with f["admin"].begin() as c:
                c.execute(
                    text("DELETE FROM platform.search_request_lease WHERE token=:lease"),
                    {"lease": foreign},
                )
        return response

    monkeypatch.setattr(adapter, "request", inspect)
    result = search(f, request)
    assert tested and result.status_code == 200, result.text
    assert release(f, result.json()["next_cursor"]).status_code == 204


def test_finalizer_replay_failure_keeps_committed_boundary_and_allows_retry(
    indexed_fixture, monkeypatch
):
    from search_platform.search import indexed

    f = indexed_fixture
    request = {"q": "shared", "size": 1}
    first = search(f, request)
    continuation = {**request, "cursor": first.json()["next_cursor"]}
    second = search(f, continuation)
    assert second.status_code == 200, second.text
    original = indexed._finalize

    def conflicting(engine, budget, result):
        return original(engine, budget, {**result, "boundary": ["conflicting-boundary"]})

    monkeypatch.setattr(indexed, "_finalize", conflicting)
    assert search(f, continuation).status_code == 503
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
    monkeypatch.setattr(indexed, "_finalize", original)
    assert search(f, continuation).json() == second.json()


def test_finalizer_checks_fixed_expiry_after_engine_and_releases_budget(
    indexed_fixture, monkeypatch
):
    import time

    from search_platform.search import indexed

    f = indexed_fixture
    monkeypatch.setattr(f["client"].app.state.settings, "search_cursor_seconds", 5)
    original = indexed._finalize

    def delayed(engine, budget, result):
        time.sleep(5.1)  # All engine I/O has completed; exercise the database-clock fence.
        return original(engine, budget, result)

    monkeypatch.setattr(indexed, "_finalize", delayed)
    result = search(f, {"q": "shared", "size": 1})
    assert result.status_code == 410, result.text
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
