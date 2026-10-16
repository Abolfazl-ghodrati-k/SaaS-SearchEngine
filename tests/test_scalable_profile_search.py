"""The existing exact public contract must also hold for compact snapshots."""

import pytest
import test_profile_search as original
import test_rich_profile_search as rich
from psycopg import ServerCursor
from sqlalchemy import event, text
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_profile_search import populated, search
from test_projection import projection as projection

from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


@pytest.fixture(autouse=True)
def enable_experimental(indexing, monkeypatch):
    monkeypatch.setattr(indexing["client"].app.state.settings, "search_scalable_enabled", True)


@pytest.mark.parametrize(
    "contract",
    [
        original.test_pages_are_durable_opaque_replayable_and_context_bound,
        original.test_stale_canonical_hits_cannot_contribute_to_facets_or_cursors,
        original.test_cursor_rejects_serving_authority_change,
        original.test_facet_value_window_labels_incomplete_enumeration,
    ],
)
def test_scalable_preserves_existing_contract(indexing, contract):
    indexing["settings"].search_scalable_enabled = True
    # The old replay test additionally asserts one legacy table row. Its public
    # assertions are covered independently below rather than changing that test.
    if contract is original.test_pages_are_durable_opaque_replayable_and_context_bound:
        test_scalable_cursor_replay_owner_and_release(indexing)
    else:
        contract(indexing)


def test_scalable_cursor_replay_owner_and_release(indexing):
    indexing["settings"].search_scalable_enabled = True
    populated(indexing)
    request = {
        "q": "shared",
        "size": 1,
        "facets": ["identifier"],
        "sort": {"field": "identifier", "direction": "asc"},
    }
    response = search(indexing, request)
    assert response.status_code == 200, response.text
    first = response.json()
    cursor = first["next_cursor"]
    assert cursor.startswith("v2.")
    response = search(indexing, {**request, "cursor": cursor})
    assert response.status_code == 200, response.text
    second = response.json()
    assert search(indexing, {**request, "cursor": cursor}).json() == second
    third = search(indexing, {**request, "cursor": second["next_cursor"]}).json()
    assert [p["items"][0]["item_id"] for p in (first, second, third)] == ["a", "b", "shared"]
    assert [p["item_total"] for p in (first, second, third)] == [3, 3, 3]
    assert third["next_cursor"] is None
    assert search(indexing, {**request, "cursor": cursor}, index=1).status_code in (400, 409)
    assert search(indexing, {**request, "size": 2, "cursor": cursor}).status_code == 400
    assert (
        search(indexing, {**request, "cursor": cursor}, token=indexing["other"]).status_code == 400
    )
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    with authenticated_transaction(indexing["runtime"], claims) as (connection, _):
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.exact_search_snapshot")
            ).scalar_one()
            == 1
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.exact_search_snapshot_item")
            ).scalar_one()
            == 3
        )
    response = indexing["client"].post(
        "/v1/search/cursors/release",
        json={"cursor": cursor},
        headers={"Authorization": "Bearer " + indexing["tokens"][0]},
    )
    assert response.status_code == 204, response.text
    assert search(indexing, {**request, "cursor": cursor}).status_code == 400
    with authenticated_transaction(indexing["runtime"], claims) as (connection, _):
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.exact_search_snapshot_item")
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize(
    "contract",
    [
        rich.test_correlated_numeric_filters_sort_facets_and_invalid_types,
        rich.test_grouped_cursor_counts_items_facets_and_unique_groups,
        rich.test_engine_cannot_forge_rich_facets_or_remove_dependency_evidence,
    ],
)
def test_scalable_rich_contract(indexing, monkeypatch, contract):
    indexing["settings"].search_scalable_enabled = True
    contract(indexing, monkeypatch)


def test_public_cursor_proof_partitions_are_explicitly_bounded(indexing, monkeypatch):
    from search_platform.search import scalable

    rich.rich(indexing, monkeypatch)
    monkeypatch.setattr(indexing["client"].app.state.settings, "search_verification_batch_size", 1)
    monkeypatch.setattr(indexing["client"].app.state.settings, "search_cursor_fetch_batch_max", 1)
    request = {"q": "shared", "size": 1, "facets": ["source"]}
    first = search(indexing, request)
    assert first.status_code == 200, first.text
    baseline = first.json()
    assert baseline["item_total"] > 1
    cursor = baseline["next_cursor"]
    original = scalable.restore
    sizes = []
    server_cursors = []

    def cursor_observed(connection, cursor, statement, parameters, context, executemany):
        if "SELECT proof FROM platform.exact_search_snapshot_item" in statement:
            server_cursors.append(isinstance(cursor, ServerCursor))

    def observed(*args, **kwargs):
        sizes.append(len(args[3]))
        return original(*args, **kwargs)

    monkeypatch.setattr(scalable, "restore", observed)
    engine = indexing["client"].app.state.engine
    event.listen(engine, "after_cursor_execute", cursor_observed)
    try:
        second = search(indexing, {**request, "cursor": cursor})
        assert second.status_code == 200, second.text
        assert second.json()["item_total"] == baseline["item_total"]
        assert second.json()["facets"] == baseline["facets"]
        assert second.json()["generation_id"] == baseline["generation_id"]
        assert search(indexing, {**request, "cursor": cursor}).json() == second.json()
        assert sizes == [1] * (baseline["item_total"] * 2)
        assert server_cursors == [True, True]
    finally:
        event.remove(engine, "after_cursor_execute", cursor_observed)
    released = indexing["client"].post(
        "/v1/search/cursors/release",
        json={"cursor": cursor},
        headers={"Authorization": "Bearer " + indexing["tokens"][0]},
    )
    assert released.status_code == 204, released.text


def test_compact_reservation_is_source_private_bounded_and_releasable(indexing):
    import hashlib

    from search_platform.contracts.errors import AcceptanceError
    from search_platform.search.exact_snapshot import release, reserve

    f = indexing
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    configured = f["settings"].model_copy(
        update={
            "search_cursor_limit": 2,
            "search_build_concurrency": 2,
            "search_snapshot_bytes": 2097152,
            "search_source_snapshot_bytes": 4194304,
        }
    )
    identifiers = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(3)]
    reserve(f["runtime"], configured, claims, identifiers[0])
    reserve(f["runtime"], configured, claims, identifiers[1])
    with pytest.raises(AcceptanceError) as failure:
        reserve(f["runtime"], configured, claims, identifiers[2])
    assert failure.value.error.code == "SEARCH_CURSOR_LIMIT"
    for bearer in (f["tokens"][1], f["other"]):
        foreign = verify_bearer("Bearer " + bearer, f["settings"])
        with authenticated_transaction(f["runtime"], foreign) as (c, _):
            assert (
                c.execute(text("SELECT count(*) FROM platform.exact_search_snapshot")).scalar_one()
                == 0
            )
            assert (
                c.execute(
                    text("SELECT count(*) FROM platform.exact_search_snapshot_item")
                ).scalar_one()
                == 0
            )
        assert not release(f["runtime"], foreign, identifiers[0])
    assert release(f["runtime"], claims, identifiers[0])
    reserve(f["runtime"], configured, claims, identifiers[2])
    assert release(f["runtime"], claims, identifiers[1])
    assert release(f["runtime"], claims, identifiers[2])
    with f["admin"].connect() as c:
        rows = c.execute(
            text(
                "SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class WHERE relname IN ('exact_search_snapshot','exact_search_snapshot_item')"
            )
        ).all()
        assert len(rows) == 2 and all(r[1] and r[2] for r in rows)


def test_failed_spool_build_releases_source_reservation(indexing, monkeypatch):
    from search_platform.contracts.errors import AcceptanceError
    from search_platform.search.scalable import Spool

    populated(indexing)

    def exhausted(self, hit):
        raise AcceptanceError(429, "SEARCH_SPOOL_LIMIT", "test exhausted")

    monkeypatch.setattr(Spool, "append", exhausted)
    response = search(indexing, {"q": "shared", "size": 1})
    assert response.status_code == 429, response.text
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    with authenticated_transaction(indexing["runtime"], claims) as (c, _):
        assert (
            c.execute(text("SELECT count(*) FROM platform.exact_search_snapshot")).scalar_one() == 0
        )
        assert (
            c.execute(text("SELECT count(*) FROM platform.exact_search_snapshot_item")).scalar_one()
            == 0
        )


@pytest.mark.parametrize(
    "enabled,boundary", [(True, "execution"), (True, "budget"), (False, "budget")]
)
@pytest.mark.parametrize("continuation", [False, True])
def test_cursor_deadline_after_commit_cleanup_preserves_owned_replay(
    indexing, monkeypatch, enabled, boundary, continuation
):
    from search_platform.search import admission, api, scalable

    monkeypatch.setattr(indexing["client"].app.state.settings, "search_scalable_enabled", enabled)
    populated(indexing)
    request = {"q": "shared", "size": 1}
    if continuation:
        first = search(indexing, request)
        assert first.status_code == 200, first.text
        request["cursor"] = first.json()["next_cursor"]
        assert request["cursor"]
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    clock = [100.0]
    committed = []
    table = "exact_search_snapshot" if enabled else "search_cursor"

    def expire():
        with authenticated_transaction(indexing["runtime"], claims) as (c, _):
            committed.append(
                c.execute(
                    text(
                        "SELECT count(*) FROM platform."
                        + table
                        + (" WHERE ready" if enabled else "")
                    )
                ).scalar_one()
            )
        clock[0] += 31

    with monkeypatch.context() as deadline_patch:
        deadline_patch.setattr(admission, "monotonic", lambda: clock[0])
        if boundary == "execution":
            original_run = scalable.run

            def run(*args, **kwargs):
                def checkpoint(stage):
                    if stage == "after_session_commit":
                        expire()

                kwargs["checkpoint"] = checkpoint
                return original_run(*args, **kwargs)

            deadline_patch.setattr(scalable, "run", run)
        else:
            original_execute = api.execute

            def execute(*args, **kwargs):
                result = original_execute(*args, **kwargs)
                expire()
                return result

            deadline_patch.setattr(api, "execute", execute)
        response = search(indexing, request)
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "SEARCH_DEADLINE_EXCEEDED"
    assert committed == [1]
    with authenticated_transaction(indexing["runtime"], claims) as (c, _):
        assert c.execute(text("SELECT count(*) FROM platform." + table)).scalar_one() == int(
            continuation
        )
        assert c.execute(
            text("SELECT count(*) FROM platform.exact_search_snapshot_item")
        ).scalar_one() == (3 if enabled and continuation else 0)
    if continuation:
        replay = search(indexing, request)
        assert replay.status_code == 200, replay.text
        assert replay.json()["item_total"] == first.json()["item_total"] == 3
        assert replay.json()["generation_id"] == first.json()["generation_id"]
        released = indexing["client"].post(
            "/v1/search/cursors/release",
            json={"cursor": request["cursor"]},
            headers={"Authorization": "Bearer " + indexing["tokens"][0]},
        )
        assert released.status_code == 204, released.text


@pytest.mark.parametrize("continuation", [False, True])
def test_canonical_payload_exhaustion_is_explicit_and_preserves_cleanup(
    indexing, monkeypatch, continuation
):
    from search_platform.search import exact_snapshot, profile

    rich.rich(indexing, monkeypatch)
    request = {"q": "shared", "size": 1, "facets": ["source"]}
    cursor = None
    if continuation:
        first = search(indexing, request)
        assert first.status_code == 200, first.text
        cursor = first.json()["next_cursor"]
        assert cursor
    original = profile._candidate_proofs
    serving_adapter = indexing["client"].app.state.search_engine
    engine_request = serving_adapter.request
    closed = []

    def constrained(*args, **kwargs):
        kwargs["max_payload_bytes"] = 1
        return original(*args, **kwargs)

    def capture(method, path, **kwargs):
        if method == "DELETE" and path == "/_search/point_in_time":
            closed.append(path)
        return engine_request(method, path, **kwargs)

    with monkeypatch.context() as bounds:
        bounds.setattr(profile, "_candidate_proofs", constrained)
        bounds.setattr(exact_snapshot, "_candidate_proofs", constrained)
        bounds.setattr(serving_adapter, "request", capture)
        response = search(indexing, {**request, **({"cursor": cursor} if cursor else {})})
    assert response.status_code == 429, response.text
    assert response.json()["error"]["code"] == "SEARCH_MEMORY_LIMIT"
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    with authenticated_transaction(indexing["runtime"], claims) as (c, _):
        assert c.execute(
            text("SELECT count(*) FROM platform.exact_search_snapshot")
        ).scalar_one() == (1 if continuation else 0)
        count = c.execute(
            text("SELECT count(*) FROM platform.exact_search_snapshot_item")
        ).scalar_one()
        assert (count > 0) is continuation
    if continuation:
        replay = search(indexing, {**request, "cursor": cursor})
        assert replay.status_code == 200, replay.text
        released = indexing["client"].post(
            "/v1/search/cursors/release",
            json={"cursor": cursor},
            headers={"Authorization": "Bearer " + indexing["tokens"][0]},
        )
        assert released.status_code == 204, released.text
    else:
        assert closed == ["/_search/point_in_time"]


def test_global_snapshot_storage_is_operator_owned_and_cross_source_bounded(indexing):
    import hashlib

    from sqlalchemy.exc import ProgrammingError

    from search_platform.contracts.errors import AcceptanceError
    from search_platform.search.exact_snapshot import release, reserve

    f = indexing
    configured = f["settings"].model_copy(update={"search_snapshot_bytes": 2097152})
    own = verify_bearer("Bearer " + f["tokens"][0], configured)
    other = verify_bearer("Bearer " + f["tokens"][1], configured)
    first, second = [hashlib.sha256(v.encode()).hexdigest() for v in ("first", "second")]
    with f["admin"].begin() as c:
        c.execute(text("UPDATE platform.exact_snapshot_policy SET global_bytes=2097152"))
    try:
        reserve(f["runtime"], configured, own, first)
        with pytest.raises(AcceptanceError):
            reserve(f["runtime"], configured, other, second)
        with pytest.raises(ProgrammingError):
            with authenticated_transaction(f["runtime"], own) as (c, _):
                c.execute(text("SELECT * FROM platform.exact_snapshot_policy"))
        assert release(f["runtime"], own, first)
        reserve(f["runtime"], configured, other, second)
        assert release(f["runtime"], other, second)
    finally:
        with f["admin"].begin() as c:
            c.execute(text("UPDATE platform.exact_snapshot_policy SET global_bytes=2147483648"))


def test_cursor_lifetime_is_operator_bounded_and_cannot_be_renewed(indexing):
    import hashlib

    from sqlalchemy.exc import ProgrammingError

    from search_platform.contracts.errors import AcceptanceError
    from search_platform.search.exact_snapshot import release, reserve

    f = indexing
    configured = f["settings"].model_copy(
        update={"search_snapshot_bytes": 2097152, "search_cursor_seconds": 1200}
    )
    own = verify_bearer("Bearer " + f["tokens"][0], configured)
    first, denied = [hashlib.sha256(v.encode()).hexdigest() for v in ("long", "denied")]
    try:
        reserve(f["runtime"], configured, own, first)
        with authenticated_transaction(f["runtime"], own) as (c, _):
            lifetime = c.execute(
                text(
                    "SELECT extract(epoch FROM expires_at-created_at) FROM platform.exact_search_snapshot WHERE token_hash=:token"
                ),
                {"token": first},
            ).scalar_one()
            assert lifetime == 1200
        with pytest.raises(ProgrammingError):
            with authenticated_transaction(f["runtime"], own) as (c, _):
                c.execute(
                    text(
                        "UPDATE platform.exact_search_snapshot SET expires_at=expires_at+interval '1 second' WHERE token_hash=:token"
                    ),
                    {"token": first},
                )
        with f["admin"].begin() as c:
            c.execute(text("UPDATE platform.exact_snapshot_policy SET max_cursor_seconds=120"))
        with pytest.raises(AcceptanceError) as failure:
            reserve(f["runtime"], configured, own, denied)
        assert failure.value.error.code == "SEARCH_CURSOR_LIMIT"
        with pytest.raises(ProgrammingError):
            with authenticated_transaction(f["runtime"], own) as (c, _):
                c.execute(text("UPDATE platform.exact_snapshot_policy SET max_cursor_seconds=3600"))
        with f["admin"].begin() as c:
            c.execute(text("UPDATE platform.exact_snapshot_policy SET max_cursor_seconds=3600"))
        # Even a caller bypassing Settings validation cannot exceed the SQL cap.
        with pytest.raises(AcceptanceError):
            reserve(
                f["runtime"],
                configured.model_copy(update={"search_cursor_seconds": 3601}),
                own,
                denied,
            )
        with authenticated_transaction(f["runtime"], own) as (c, _):
            assert (
                c.execute(
                    text(
                        "SELECT count(*) FROM platform.exact_search_snapshot WHERE token_hash=:token"
                    ),
                    {"token": denied},
                ).scalar_one()
                == 0
            )
    finally:
        release(f["runtime"], own, first)
        with f["admin"].begin() as c:
            c.execute(text("UPDATE platform.exact_snapshot_policy SET max_cursor_seconds=3600"))
