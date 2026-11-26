"""Real route journeys, accepted authority, immutable replay and terminal retention."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar

import pytest
from sqlalchemy import event, text
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_projection import projection as projection
from test_rich_profile_search import rich

from search_platform.accounts import search_billing

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def call(f, path, body, token=None):
    return f["client"].post(
        path, json=body, headers={"Authorization": "Bearer " + (token or f["tokens"][0])}
    )


@pytest.fixture
def contextual_fixture(indexing, monkeypatch):
    f = indexing
    rich(f, monkeypatch)
    with f["admin"].connect() as c:
        g = (
            c.execute(
                text(
                    "SELECT * FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                ),
                {"t": f["tenants"][0]},
            )
            .mappings()
            .one()
        )
    candidate = {
        "schema_version": "1.0",
        "compilation_id": g["compilation_id"],
        "compiled_semantic_digest": g["compiled_semantic_digest"],
        "revision": 1,
        "global_facets": [
            {
                "id": "brand",
                "field": "brand",
                "priority": 1,
                "domain": {"kind": "open_keyword"},
                "initial_limit": 1,
                "browse_size": 1,
            }
        ],
        "default_global_facets": ["brand"],
    }
    f["contextual_candidate"] = candidate
    response = call(
        f,
        "/v1/contextual-facet-policies/revisions",
        {"publication_id": "first", "expected_head_revision": None, "candidate": candidate},
    )
    assert response.status_code == 201, response.text
    f["contextual_policy"] = response.json()
    settings = f["client"].app.state.settings
    settings.search_indexed_enabled = True
    try:
        yield f
    finally:
        settings.search_indexed_enabled = False
        with f["admin"].begin() as c:
            p = {"t": f["tenants"][0]}
            c.execute(text("DELETE FROM platform.indexed_search_session WHERE tenant_id=:t"), p)
            c.execute(text("DELETE FROM platform.search_request_lease WHERE tenant_id=:t"), p)
            c.execute(
                text("DELETE FROM platform.contextual_facet_policy_head WHERE tenant_id=:t"), p
            )
            c.execute(
                text("DELETE FROM platform.contextual_facet_policy_revision WHERE tenant_id=:t"), p
            )


def test_real_journeys_and_driver_budgets(contextual_fixture, monkeypatch):
    f = contextual_fixture
    engine = f["client"].app.state.engine
    adapter = f["client"].app.state.search_engine
    original = adapter.request
    serial = True
    metrics = {"paths": {}, "engine": [], "control_sql_jsonb": [], "lease_jsonb": []}
    captured_control = []
    counts = {"sql": 0, "transactions": 0, "search": 0, "pit": 0}
    billing_counts = {"sql": 0, "transactions": 0}
    preparing_billing = ContextVar("budget_preparing_billing", default=False)
    original_prepare = search_billing._prepare

    def prepare(*args, **kwargs):
        token = preparing_billing.set(True)
        try:
            return original_prepare(*args, **kwargs)
        finally:
            preparing_billing.reset(token)

    monkeypatch.setattr(search_billing, "_prepare", prepare)

    def reset_counts():
        counts.update(dict.fromkeys(counts, 0))
        billing_counts.update(dict.fromkeys(billing_counts, 0))

    def assert_search_budget(pit):
        # Retain the contextual operation's original budget, and independently
        # bound the complete HTTP route's committed billing eligibility checks.
        assert billing_counts == {"sql": 4, "transactions": 1}
        core = {name: value - billing_counts.get(name, 0) for name, value in counts.items()}
        assert core == {"sql": 3, "transactions": 2, "search": 1, "pit": pit}
        assert counts == {"sql": 7, "transactions": 3, "search": 1, "pit": pit}
        return {
            "billing_preparation": dict(billing_counts),
            "contextual_operation": core,
        }

    def sql(*args):
        counts["sql"] += 1
        if preparing_billing.get():
            billing_counts["sql"] += 1
        if "prepare_contextual_request" in args[2]:
            captured_control.append((args[2], args[3]))

    def begin(*args):
        counts["transactions"] += 1
        if preparing_billing.get():
            billing_counts["transactions"] += 1

    def request(method, path, **kwargs):
        if serial:
            assert engine.pool.checkedout() == 0
        if path == "/_search":
            counts["search"] += 1
        if path.endswith("/_search/point_in_time") and method == "POST":
            counts["pit"] += 1
        response = original(method, path, **kwargs)
        if path == "/_search":
            from test_indexed_compact_live import partition

            metrics["engine"].append(
                {
                    "decoded_bytes": len(response.content),
                    "partitions": partition(response.json()),
                    "nested_within_hits": sum(
                        len(
                            __import__("json")
                            .dumps(
                                h.get("inner_hits", {}), ensure_ascii=False, separators=(",", ":")
                            )
                            .encode()
                        )
                        for h in response.json().get("hits", {}).get("hits", [])
                        if "inner_hits" in h
                    ),
                }
            )
        elif path.endswith("/_search/point_in_time") and method == "POST":
            metrics["pit_control_bytes"] = len(response.content)
            with f["admin"].connect() as c:
                metrics["lease_jsonb"].append(
                    dict(
                        c.execute(
                            text(
                                "SELECT octet_length(indexed_operation::text) AS operation,octet_length((indexed_operation->'normalized')::text) AS request,octet_length((indexed_operation->'policy_binding')::text) AS binding FROM platform.search_request_lease WHERE tenant_id=:t"
                            ),
                            {"t": f["tenants"][0]},
                        )
                        .mappings()
                        .one()
                    )
                )
        return response

    monkeypatch.setattr(adapter, "request", request)
    event.listen(engine, "before_cursor_execute", sql)
    event.listen(engine, "begin", begin)

    def database_error(context):
        raise RuntimeError(context.original_exception.diag.message_primary)

    event.listen(engine, "handle_error", database_error)
    try:
        first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
        assert first.status_code == 200, first.text
        budget = assert_search_budget(1)
        metrics["paths"]["first"] = {**counts, **budget, "public_bytes": len(first.content)}
        with f["admin"].connect() as c:
            for stmt, params in captured_control:
                metrics["control_sql_jsonb"].append(
                    c.exec_driver_sql(
                        "SELECT octet_length(to_jsonb(q)::text) FROM (" + stmt + ") q", params
                    ).scalar_one()
                )
            metrics["session_jsonb"] = dict(
                c.execute(
                    text(
                        "SELECT octet_length(contextual_request::text) AS request,octet_length(contextual_policy_binding::text) AS binding,octet_length(facet_snapshot::text) AS snapshot FROM platform.indexed_search_session WHERE tenant_id=:t"
                    ),
                    {"t": f["tenants"][0]},
                )
                .mappings()
                .one()
            )
            metrics["boundary_jsonb"] = list(
                c.execute(
                    text(
                        "SELECT octet_length(payload::text) FROM platform.indexed_facet_boundary WHERE tenant_id=:t"
                    ),
                    {"t": f["tenants"][0]},
                ).scalars()
            )
        result = first.json()
        assert result["item_total"] == 3 and result["group_total"] is None
        assert result["facets"][0]["buckets"] == [{"value": "brand", "count": 2}]
        cursor = result["facets"][0]["more_cursor"]
        assert cursor
        reset_counts()
        next_page = call(f, "/v2/search", {"cursor": result["next_cursor"]})
        assert next_page.status_code == 200, next_page.text
        budget = assert_search_budget(0)
        metrics["paths"]["continuation"] = {
            **counts,
            **budget,
            "public_bytes": len(next_page.content),
        }
        assert next_page.json()["facets"] == result["facets"]
        reset_counts()
        more = call(f, "/v2/search/facets/more", {"cursor": cursor})
        assert more.status_code == 200, more.text
        budget = assert_search_budget(0)
        metrics["paths"]["facet"] = {**counts, **budget, "public_bytes": len(more.content)}
        assert more.json()["facet"]["complete"] and more.json()["facet"]["buckets"] == []
        reset_counts()
        replay = call(f, "/v2/search/facets/more", {"cursor": cursor})
        assert replay.content == more.content, replay.text
        budget = assert_search_budget(0)
        metrics["paths"]["facet_replay"] = {**counts, **budget, "public_bytes": len(replay.content)}
        reset_counts()
        hit_replay = call(f, "/v2/search", {"cursor": result["next_cursor"]})
        assert hit_replay.content == next_page.content, hit_replay.text
        budget = assert_search_budget(0)
        metrics["paths"]["hit_replay"] = {
            **counts,
            **budget,
            "public_bytes": len(hit_replay.content),
        }
        serial = False
        with ThreadPoolExecutor(max_workers=2) as pool:
            copies = list(
                pool.map(lambda _: call(f, "/v2/search/facets/more", {"cursor": cursor}), range(2))
            )
        assert all(r.content == more.content for r in copies), [r.text for r in copies]
        serial = True
        settings = f["client"].app.state.settings
        settings.search_indexed_enabled = False
        assert call(f, "/v2/search", {"q": "shared"}).status_code == 409
        assert call(f, "/v2/search", {"cursor": result["next_cursor"]}).status_code == 200
        assert call(f, "/v2/search", {"cursor": cursor}).status_code == 400
        assert (
            call(f, "/v2/search/facets/more", {"cursor": result["context"]["token"]}).status_code
            == 400
        )
        assert (
            call(f, "/v2/search", {"cursor": result["next_cursor"], "q": "changed"}).status_code
            == 400
        )
        assert (
            call(
                f,
                "/v2/search/contexts/release",
                {"context": result["context"]["token"]},
                f["other"],
            ).status_code
            == 204
        )
        assert call(f, "/v2/search/facets/more", {"cursor": cursor}).status_code == 200
        reset_counts()
        assert (
            call(
                f, "/v2/search/contexts/release", {"context": result["context"]["token"]}
            ).status_code
            == 204
        )
        assert counts["sql"] == 2 and counts["transactions"] == 1
        assert billing_counts == {"sql": 0, "transactions": 0}
        metrics["paths"]["release"] = {**counts, "public_bytes": 0}
        directory = os.environ.get("IMPL02B_EVIDENCE_DIR")
        if directory:
            import json
            from pathlib import Path

            Path(directory, "journeys.json").write_text(json.dumps(metrics, indent=2) + "\n")
        assert call(f, "/v2/search/facets/more", {"cursor": cursor}).status_code == 400
    finally:
        event.remove(engine, "before_cursor_execute", sql)
        event.remove(engine, "begin", begin)
        event.remove(engine, "handle_error", database_error)


@pytest.mark.parametrize("grouping", ["none", "canonical_group"])
@pytest.mark.parametrize("empty", [False, True])
def test_terminal_context_is_real_and_counted(contextual_fixture, grouping, empty):
    f = contextual_fixture
    response = call(
        f,
        "/v2/search",
        {
            "q": "no-match" if empty else "shared",
            "size": 4,
            "grouping": grouping,
            "explore_facets": True,
        },
    )
    assert response.status_code == 200, response.text
    r = response.json()
    assert r["context"] and r["next_cursor"] is None
    assert (r["item_total"] == 0) == empty
    with f["admin"].connect() as c:
        row = c.execute(
            text(
                "SELECT indexed_item_total,indexed_group_total,facet_snapshot FROM platform.indexed_search_session WHERE tenant_id=:t"
            ),
            {"t": f["tenants"][0]},
        ).one()
        assert (
            row[0] == r["item_total"]
            and row[1] == r["group_total"]
            and row[2]["facets"] == r["facets"]
        )
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.indexed_search_boundary WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
    assert (
        call(f, "/v2/search/contexts/release", {"context": r["context"]["token"]}).status_code
        == 204
    )


def test_fresh_process_and_policy_head_do_not_change_saved_facets(contextual_fixture):
    import json
    import subprocess
    import sys

    f = contextual_fixture
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    original = first.json()
    candidate = {
        **f["contextual_candidate"],
        "revision": 2,
        "global_facets": [{**f["contextual_candidate"]["global_facets"][0], "browse_size": 2}],
    }
    assert (
        call(
            f,
            "/v1/contextual-facet-policies/revisions",
            {"candidate": candidate, "publication_id": "second", "expected_head_revision": 1},
        ).status_code
        == 201
    )
    for path, cursor in [
        ("/v2/search", original["next_cursor"]),
        ("/v2/search/facets/more", original["facets"][0]["more_cursor"]),
    ]:
        expected = call(f, path, {"cursor": cursor})
        assert expected.status_code == 200, expected.text
        child = subprocess.run(
            [sys.executable, "tests/contextual_facet_restart_probe.py"],
            input=json.dumps(
                {"path": path, "request": {"cursor": cursor}, "bearer": f["tokens"][0]}
            ),
            text=True,
            capture_output=True,
            timeout=45,
            check=True,
        )
        value = json.loads(child.stdout)
        assert value["status"] == 200 and value["body"] == expected.json()
        assert value["body"]["policy"]["revision"] == 1


@pytest.mark.parametrize(
    "mutation",
    ["unknown", "ordinary_group_total", "bad_boundary", "oversized_snapshot", "missing_digest"],
)
def test_direct_sql_failure_commit_is_atomic(contextual_fixture, monkeypatch, mutation):
    from copy import deepcopy

    from search_platform.indexing.document import canonical_json
    from search_platform.search import indexed

    f = contextual_fixture
    original = indexed._finalize
    statuses = []

    def finalize(engine, budget, result):
        bad = deepcopy(result)
        if mutation == "unknown":
            bad["owner"] = "forged"
        if mutation == "ordinary_group_total":
            bad["group_total"] = bad["item_total"]
        if mutation == "bad_boundary":
            bad["boundaries"][0]["facet"] = "unrequested"
        if mutation == "oversized_snapshot":
            bad["facets"]["extra"] = "x" * 65536
        if mutation == "missing_digest":
            bad["boundaries"][0]["payload"].pop("content_digest")
        # Deliberately commit the returned failure status. No partial session may survive.
        with indexed._completion(engine) as c:
            status = c.execute(
                text(
                    "SELECT platform.finalize_indexed_request(CAST(:lease AS uuid),:binding,CAST(:result AS jsonb))"
                ),
                {
                    "lease": budget["lease"],
                    "binding": budget["binding"],
                    "result": canonical_json(bad),
                },
            ).scalar_one()
            statuses.append(status)
        assert status in ("operation_invalid", "response_limit")
        with f["admin"].connect() as c:
            assert (
                c.execute(
                    text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"),
                    {"t": f["tenants"][0]},
                ).scalar_one()
                == 0
            )
        return original(engine, budget, result)

    monkeypatch.setattr(indexed, "_finalize", finalize)
    response = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert response.status_code == 200, response.text
    assert statuses


def test_capability_substitution_and_history_refusal(contextual_fixture, monkeypatch):
    import importlib
    from copy import deepcopy

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy.exc import DBAPIError

    from search_platform.indexing.document import canonical_json
    from search_platform.search import indexed

    f = contextual_fixture
    original = indexed._finalize

    def guarded(engine, budget, result):
        with indexed._completion(engine) as c:
            operation = c.execute(
                text("SELECT platform.begin_indexed_finalization(CAST(:lease AS uuid),:binding)"),
                {"lease": budget["lease"], "binding": budget["binding"]},
            ).scalar_one()
            for key, value in [
                ("token", "0" * 64),
                ("policy_digest", "sha256:" + "0" * 64),
                ("compilation", "foreign"),
                ("size", 99),
                ("page", 3),
                ("generation", "00000000-0000-0000-0000-000000000001"),
            ]:
                forged = {**operation, key: value}
                assert (
                    c.execute(
                        text(
                            "SELECT platform.finalize_contextual_request(CAST(:lease AS uuid),CAST(:o AS jsonb),CAST(:r AS jsonb))"
                        ),
                        {
                            "lease": budget["lease"],
                            "o": canonical_json(forged),
                            "r": canonical_json(result),
                        },
                    ).scalar_one()
                    == "capability_invalid"
                )
            bad = deepcopy(operation)
            bad["policy_binding"]["members_digest"] = "sha256:" + "0" * 64
            assert (
                c.execute(
                    text(
                        "SELECT platform.validate_contextual_operation(CAST(:g AS uuid),CAST(:o AS jsonb))"
                    ),
                    {"g": operation["generation"], "o": canonical_json(bad)},
                ).scalar_one()
                is False
            )
        return original(engine, budget, result)

    monkeypatch.setattr(indexed, "_finalize", guarded)
    response = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert response.status_code == 200, response.text
    migration = importlib.import_module("migrations.versions.0085_contextual_facets")

    def refuses_downgrade(message):
        # Later migrations are intentionally irreversible. Exercise the actual
        # 0085 guard in place without traversing them or changing Alembic state.
        with f["admin"].connect() as connection:
            transaction = connection.begin()
            try:
                with Operations.context(MigrationContext.configure(connection)):
                    with pytest.raises(DBAPIError, match=message):
                        migration.downgrade()
            finally:
                transaction.rollback()

    refuses_downgrade("Drain v2 sessions/leases and archive policy history")
    assert (
        call(
            f, "/v2/search/contexts/release", {"context": response.json()["context"]["token"]}
        ).status_code
        == 204
    )
    refuses_downgrade("archive policy history")


def test_replay_resolves_committed_metadata_before_digest(contextual_fixture, monkeypatch):
    from copy import deepcopy

    from search_platform.search import indexed

    f = contextual_fixture
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    cursor = first.json()["facets"][0]["more_cursor"]
    one = call(f, "/v2/search/facets/more", {"cursor": cursor})
    assert one.status_code == 200, one.text
    original = indexed._finalize

    def different_completion(engine, budget, result):
        proposed = deepcopy(result)
        boundary = proposed["boundaries"][0]["payload"]
        # Simulate a stale budget-derived proposal after another attempt committed.
        boundary["metadata"] = {
            "complete": False,
            "completion_reason": "state_limit",
            "next": False,
        }
        boundary["digest"] = "0" * 64
        return original(engine, budget, proposed)

    monkeypatch.setattr(indexed, "_finalize", different_completion)
    replay = call(f, "/v2/search/facets/more", {"cursor": cursor})
    assert replay.content == one.content, replay.text


def test_sibling_state_exhaustion_keeps_initial_and_facet_replay_after_restart(contextual_fixture):
    import json
    import subprocess
    import sys
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy.exc import DBAPIError

    from search_platform.indexing.document import canonical_json, identity
    from search_platform.search.contextual import decode
    from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

    f = contextual_fixture
    settings = f["client"].app.state.settings
    # Two configured native-key views with distinct IDs, limits and priorities.
    candidate = {
        **f["contextual_candidate"],
        "revision": 2,
        "global_facets": [
            f["contextual_candidate"]["global_facets"][0],
            {**f["contextual_candidate"]["global_facets"][0], "id": "brand_browse", "priority": 2},
        ],
        "default_global_facets": ["brand", "brand_browse"],
    }
    assert (
        call(
            f,
            "/v1/contextual-facet-policies/revisions",
            {"candidate": candidate, "publication_id": "two-groups", "expected_head_revision": 1},
        ).status_code
        == 201
    )
    with f["admin"].connect() as c:
        index = c.execute(
            text(
                "SELECT physical_index FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
            ),
            {"t": f["tenants"][0]},
        ).scalar_one()
    adapter = f["client"].app.state.search_engine
    # Give page1 a real nonterminal value; the committed metadata must stay next=true.
    assert (
        adapter.request(
            "POST",
            f"/{index}/_update/{identity(f['tenants'][0], 'b')}",
            json={"doc": {"brand_id": "z"}},
        ).status_code
        == 200
    )
    adapter.request("POST", f"/{index}/_refresh").raise_for_status()
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    r = first.json()
    cursor = r["facets"][0]["more_cursor"]
    page = call(f, "/v2/search/facets/more", {"cursor": cursor})
    assert page.status_code == 200 and page.json()["facet"]["more_cursor"], page.text
    token_hash = decode(r["context"]["token"], "context", settings)[0]
    claims = verify_bearer("Bearer " + f["tokens"][0], settings)

    def append(facet, page_number, input_after, output_after):
        payload = {
            "input": input_after,
            "output": output_after,
            "metadata": {"complete": False, "completion_reason": "window", "next": True},
            "digest": "0" * 64,
            "content_digest": "0" * 64,
        }
        with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
            c.execute(
                text(
                    "INSERT INTO platform.indexed_facet_boundary VALUES(:t,:s,:token,:facet,:page,CAST(:payload AS jsonb))"
                ),
                {
                    "t": claims.tenant_id,
                    "s": claims.source_id,
                    "token": token_hash,
                    "facet": facet,
                    "page": page_number,
                    "payload": canonical_json(payload),
                },
            )

    after = {"value": "z"}
    # Finite synthetic committed boundaries, no bucket pages or timer workload.
    for n in range(2, 16):
        output = {"value": "😀" * 124 + str(n).zfill(4)}
        append("brand", n, after, output)
        after = output
    after = {"value": "brand"}
    exhausted = False
    for n in range(1, 41):
        output = {"value": "😀" * 124 + str(n).zfill(4)}
        try:
            append("brand_browse", n, after, output)
        except DBAPIError as e:
            assert "facet_state_limit" in str(e.orig)
            exhausted = True
            break
        after = output
    assert exhausted
    with f["admin"].connect() as c:
        before = c.execute(
            text(
                "SELECT count(*),sum(octet_length(payload::text)+octet_length(facet_id)+32) FROM platform.indexed_facet_boundary WHERE token_hash=:token"
            ),
            {"token": token_hash},
        ).one()
    with ThreadPoolExecutor(max_workers=2) as pool:
        replays = list(
            pool.map(lambda _: call(f, "/v2/search/facets/more", {"cursor": cursor}), range(2))
        )
    assert all(response.content == page.content for response in replays)
    continued = call(f, "/v2/search", {"cursor": r["next_cursor"]})
    assert continued.status_code == 200 and continued.json()["facets"] == r["facets"], (
        continued.text
    )
    child = subprocess.run(
        [sys.executable, "tests/contextual_facet_restart_probe.py"],
        input=json.dumps(
            {
                "path": "/v2/search/facets/more",
                "request": {"cursor": cursor},
                "bearer": f["tokens"][0],
            }
        ),
        text=True,
        capture_output=True,
        check=True,
        timeout=45,
    )
    fresh = json.loads(child.stdout)
    assert fresh["status"] == 200 and fresh["body"] == page.json()
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT count(*),sum(octet_length(payload::text)+octet_length(facet_id)+32) FROM platform.indexed_facet_boundary WHERE token_hash=:token"
                ),
                {"token": token_hash},
            ).one()
            == before
        )


def test_revocation_is_next_request_and_release_race_cannot_resurrect(
    contextual_fixture, monkeypatch
):
    from search_platform.search import indexed

    f = contextual_fixture
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    r = first.json()
    original = indexed._finalize

    def revoked(engine, budget, result):
        with f["admin"].begin() as c:
            c.execute(
                text(
                    "UPDATE platform.source_registration SET active=false WHERE tenant_id=:t AND source_id='source'"
                ),
                {"t": f["tenants"][0]},
            )
        return original(engine, budget, result)

    monkeypatch.setattr(indexed, "_finalize", revoked)
    accepted = call(f, "/v2/search", {"cursor": r["next_cursor"]})
    assert accepted.status_code == 200, accepted.text
    assert call(f, "/v2/search", {"cursor": r["next_cursor"]}).status_code in (401, 403)
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.source_registration SET active=true WHERE tenant_id=:t AND source_id='source'"
            ),
            {"t": f["tenants"][0]},
        )

    def released(engine, budget, result):
        assert (
            call(f, "/v2/search/contexts/release", {"context": r["context"]["token"]}).status_code
            == 204
        )
        return original(engine, budget, result)

    monkeypatch.setattr(indexed, "_finalize", released)
    raced = call(f, "/v2/search", {"cursor": r["next_cursor"]})
    assert raced.status_code == 400, raced.text
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )


def test_managed_scoped_profile_filters_numeric_restart_and_multiple_scopes(indexing, monkeypatch):
    import json
    import subprocess
    import sys

    import test_extended_rich_profile as extended_profiles
    from test_contextual_facets_live import policy
    from test_lexical_registry import field

    from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
    from search_platform.indexing.document import identity

    f = indexing
    base = extended_profiles.fields

    def fields(weight=10):
        return base(weight) + [
            field(
                name="category",
                path="category_direct_ids",
                type="keyword",
                filterable=True,
                facetable=True,
                sortable=True,
            )
        ]

    monkeypatch.setattr(extended_profiles, "fields", fields)
    extended_profiles.extended(f, monkeypatch)
    with f["admin"].connect() as c:
        g = (
            c.execute(
                text(
                    "SELECT g.*,c.compiled_artifact FROM platform.search_generation g JOIN platform.lexical_registry_compilation c USING(tenant_id,compilation_id) WHERE g.tenant_id=:t AND g.state='active'"
                ),
                {"t": f["tenants"][0]},
            )
            .mappings()
            .one()
        )
    candidate = policy(CompiledLexicalRegistry.model_validate(g["compiled_artifact"])).model_dump(
        mode="json"
    )
    candidate.update(
        compilation_id=g["compilation_id"], compiled_semantic_digest=g["compiled_semantic_digest"]
    )
    candidate["scopes"][0]["attribute_filter_fields"] = ["color", "flag", "width"]
    candidate["scopes"][0]["facets"][1].update(id="flag", field="flag")
    candidate["scopes"][0]["default_facets"] = ["color", "flag"]
    candidate["scopes"].append(
        {
            "id": "phones",
            "root_category_id": "phones",
            "include_descendants": False,
            "profile_id": None,
            "attribute_filter_fields": [],
            "facets": [],
            "default_facets": [],
        }
    )
    candidate["global_facets"][0]["domain"]["scope_ids"] = ["devices", "phones"]
    adapter = f["client"].app.state.search_engine
    for item in ("a", "b"):
        assert (
            adapter.request(
                "POST",
                f"/{g['physical_index']}/_update/{identity(f['tenants'][0], item)}",
                json={"doc": {"category_direct_ids": ["phones"]}},
            ).status_code
            == 200
        )
    adapter.request("POST", f"/{g['physical_index']}/_refresh").raise_for_status()
    result = call(
        f,
        "/v1/contextual-facet-policies/revisions",
        {"publication_id": "scoped", "candidate": candidate, "expected_head_revision": None},
    )
    assert result.status_code == 201, result.text
    monkeypatch.setattr(f["client"].app.state.settings, "search_indexed_enabled", True)
    try:
        first = call(
            f,
            "/v2/search",
            {
                "q": "shared",
                "size": 1,
                "category_scopes": ["devices"],
                "explore_facets": True,
                "sort": {"field": "width", "direction": "asc"},
                "filters": [{"field": "width", "operator": "range", "value": {"gte": 1000}}],
            },
        )
        assert first.status_code == 200, first.text
        r = first.json()
        assert r["item_total"] == 2 and r["profile_id"] == "devices"
        assert r["facets"][0]["buckets"] == [
            {"value": "devices", "count": 2},
            {"value": "phones", "count": 2},
        ]
        child = subprocess.run(
            [sys.executable, "tests/contextual_facet_restart_probe.py"],
            input=json.dumps(
                {
                    "path": "/v2/search",
                    "request": {"cursor": r["next_cursor"]},
                    "bearer": f["tokens"][0],
                }
            ),
            text=True,
            capture_output=True,
            check=True,
            timeout=45,
        )
        fresh = json.loads(child.stdout)
        assert fresh["status"] == 200 and fresh["body"]["facets"] == r["facets"]
        assert fresh["body"]["items"][0]["item_id"] == "b"
        selected = call(
            f,
            "/v2/search",
            {
                "q": "shared",
                "category_scopes": ["devices"],
                "filters": [{"field": "color", "operator": "in", "value": ["blue", "retired"]}],
            },
        )
        assert selected.status_code == 200, selected.text
        assert selected.json()["item_total"] == 1
        color = next(g for g in selected.json()["facets"] if g["id"] == "color")
        assert color["selected"] == [
            {"value": "blue", "count": 1},
            {"value": "retired", "count": 0},
        ]
        broad = call(
            f,
            "/v2/search",
            {
                "q": "shared",
                "category_scopes": ["devices", "phones"],
                "sort": {"field": "category", "direction": "asc"},
            },
        )
        assert broad.status_code == 200, broad.text
        assert (
            broad.json()["item_total"] == 2
            and len(broad.json()["facets"]) == 2
            and broad.json()["profile_id"] is None
        )
        invalid = call(
            f,
            "/v2/search",
            {
                "q": "shared",
                "category_scopes": ["devices", "phones"],
                "filters": [{"field": "color", "operator": "equals", "value": "red"}],
            },
        )
        assert (
            invalid.status_code == 422
            and invalid.json()["error"]["code"] == "FACET_CATEGORY_REQUIRED"
        )
    finally:
        with f["admin"].begin() as c:
            for table in (
                "indexed_search_session",
                "contextual_facet_policy_head",
                "contextual_facet_policy_revision",
            ):
                c.execute(
                    text(f"DELETE FROM platform.{table} WHERE tenant_id=:t"), {"t": f["tenants"][0]}
                )


def test_hit_capability_cannot_append_facet_state(contextual_fixture, monkeypatch):
    from copy import deepcopy

    from search_platform.indexing.document import canonical_json
    from search_platform.search import indexed

    f = contextual_fixture
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    original = indexed._finalize

    def forged(engine, budget, result):
        bad = deepcopy(result)
        bad["boundaries"] = [
            {
                "facet": "brand",
                "page": 1,
                "payload": {
                    "input": {"value": "brand"},
                    "output": None,
                    "metadata": {"complete": True, "completion_reason": "exhausted", "next": False},
                    "digest": "0" * 64,
                    "content_digest": "0" * 64,
                },
            }
        ]
        with indexed._completion(engine) as c:
            assert (
                c.execute(
                    text(
                        "SELECT platform.finalize_indexed_request(CAST(:lease AS uuid),:binding,CAST(:result AS jsonb))"
                    ),
                    {
                        "lease": budget["lease"],
                        "binding": budget["binding"],
                        "result": canonical_json(bad),
                    },
                ).scalar_one()
                == "operation_invalid"
            )
        return original(engine, budget, result)

    monkeypatch.setattr(indexed, "_finalize", forged)
    result = call(f, "/v2/search", {"cursor": first.json()["next_cursor"]})
    assert result.status_code == 200, result.text
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.indexed_facet_boundary WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 1
        )
