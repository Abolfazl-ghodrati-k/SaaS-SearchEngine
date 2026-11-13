"""Real driver round trips; optional starting-HEAD module supplies the baseline."""

import importlib.util
import json
import os
from uuid import UUID

import pytest
from sqlalchemy import event
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_capability_parity import converge_item
from test_indexing import indexing as indexing
from test_profile_search import populated
from test_projection import projection as projection
from test_publication import publication, publication_body
from test_rich_profile_search import rich

from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.search import indexed
from search_platform.tenancy.authentication import verify_bearer

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


@pytest.mark.parametrize("grouped", [False, True])
def test_live_application_round_trips(indexing, monkeypatch, grouped):
    f = indexing
    if grouped:
        target, _ = rich(f, monkeypatch)
        assert (
            post(
                f,
                body(
                    event_id="counts-c",
                    entity={"type": "item", "id": "c"},
                    payload={"title": "shared item"},
                ),
            ).status_code
            == 202
        )
        assert (
            publication(
                f, 0, ["c"], value=publication_body(["c"], publication_id="counts-publication")
            ).status_code
            == 202
        )
        converge_item(f, UUID(target["generation_id"]))
    else:
        populated(f)
    runtime = f["client"].app.state.engine
    adapter = f["client"].app.state.search_engine
    settings = f["client"].app.state.settings
    monkeypatch.setattr(settings, "search_indexed_enabled", True)
    query = {"q": "shared", "size": 1, "facets": ["brand" if grouped else "identifier"]}
    if grouped:
        query["grouping"] = "canonical_group"
        query["sort"] = {"field": "identifier", "direction": "asc"}
    claims = verify_bearer("Bearer " + f["tokens"][0], settings)
    modules = {"after": indexed}
    if path := os.environ.get("IMPL01_BASELINE_PATH"):
        spec = importlib.util.spec_from_file_location("impl01_baseline", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules = {"before": module, **modules}
    state = {"sql": 0, "transactions": 0, "authentication": 0}
    observed = {}
    original = adapter.request

    def check(*args, **kwargs):
        assert runtime.pool.checkedout() == 0
        return original(*args, **kwargs)

    def statement(conn, cursor, sql, parameters, context, many):
        state["sql"] += 1
        state["authentication"] += int("authenticate_source_context" in sql)

    def begin(conn):
        state["transactions"] += 1

    def measure(callback):
        state.update(sql=0, transactions=0, authentication=0)
        result = callback()
        return result, dict(state)

    monkeypatch.setattr(adapter, "request", check)
    event.listen(runtime, "before_cursor_execute", statement)
    event.listen(runtime, "begin", begin)
    try:
        for name, module in modules.items():
            first, first_count = measure(
                lambda: module.run(
                    runtime,
                    adapter,
                    settings,
                    claims,
                    ProfileSearchRequest(**query),
                )
            )
            second, second_count = measure(
                lambda: module.run(
                    runtime,
                    adapter,
                    settings,
                    claims,
                    ProfileSearchRequest(**query, cursor=first.next_cursor),
                )
            )
            assert second.next_cursor and first.item_total == second.item_total == (
                4 if grouped else 3
            )
            assert second.facets == first.facets
            terminal, terminal_count = measure(
                lambda: module.run(
                    runtime,
                    adapter,
                    settings,
                    claims,
                    ProfileSearchRequest(**query, cursor=second.next_cursor),
                )
            )
            assert terminal.next_cursor is None
            _, release_count = measure(
                lambda: module.release(runtime, adapter, settings, claims, first.next_cursor)
            )
            observed[name] = {
                "first_page": first_count,
                "continuation": second_count,
                "terminal": terminal_count,
                "release": release_count,
            }
            expected = (
                ([7, 9, 8, 2] if grouped else [7, 8, 7, 2])
                if name == "before"
                else ([4, 6, 6, 2] if grouped else [4, 5, 5, 2])
            )
            assert [entry["sql"] for entry in observed[name].values()] == expected
            assert [entry["transactions"] for entry in observed[name].values()] == [2, 2, 2, 1]
    finally:
        event.remove(runtime, "before_cursor_execute", statement)
        event.remove(runtime, "begin", begin)
    print(
        "IMPL01_LIVE_COUNTS="
        + json.dumps({"grouped" if grouped else "ordinary": observed}, sort_keys=True)
    )
