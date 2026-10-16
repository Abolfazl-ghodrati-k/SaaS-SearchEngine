import importlib.util
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from uuid import UUID, uuid4

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_generation_activation import _activate
from test_generation_retirement import claims, history, request_retirement, states
from test_generation_rollback import finish_rollback, request_rollback, retained_target
from test_indexing import create_fixture_index, delete_fixture_indexes, generation
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_plan_generation_activation import request_activation
from test_projection import projection as projection

from search_platform.configuration import compiled_index_construction
from search_platform.indexing import cleanup
from search_platform.indexing.compiled_index import construction_body
from search_platform.projection.store import worker_transaction
from search_platform.search.service import resolve_active_generation, search
from search_platform.tenancy.authentication import authenticated_transaction


def url(target):
    return f"/v1/generations/{target}/cleanup"


def request_cleanup(fixture, target, identifier=None, index=0):
    identifier = identifier or uuid4()
    return fixture["client"].post(
        url(target),
        json={},
        headers={**headers(fixture, index), "Idempotency-Key": str(identifier)},
    ), identifier


def retired_target(fixture):
    target, plan, source = retained_target(fixture)
    response, _ = request_retirement(fixture, target["generation_id"])
    assert response.status_code == 201, response.text
    return target, plan, source


def take(fixture, worker="gc", lease=30):
    work = cleanup.claim(fixture["worker"], fixture["tenants"][0], worker, lease)
    assert work is not None
    return work


def row(fixture):
    with fixture["admin"].connect() as connection:
        return dict(
            connection.execute(
                text("SELECT * FROM platform.generation_cleanup WHERE tenant_id=:t"),
                {"t": fixture["tenants"][0]},
            )
            .mappings()
            .one()
        )


def expire(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_cleanup
          SET lease_until=CASE WHEN status='cleaning' THEN clock_timestamp()-interval '1 second' ELSE NULL END,next_attempt_at=clock_timestamp()
          WHERE tenant_id=:t"""),
            {"t": fixture["tenants"][0]},
        )


def owned_body(fixture, target):
    with worker_transaction(fixture["worker"], fixture["tenants"][0]) as connection:
        generation = (
            connection.execute(
                text("""SELECT * FROM platform.search_generation
          WHERE tenant_id=:t AND generation_id=:g"""),
                {"t": fixture["tenants"][0], "g": target["generation_id"]},
            )
            .mappings()
            .one()
        )
        artifact = compiled_index_construction._load_artifact(connection, generation)
        from search_platform.indexing.compiled_index import contract_digest

        return construction_body(
            artifact, compiled_index_construction._ownership(generation, contract_digest(artifact))
        )


def publish_current(fixture, created):
    from test_plan_generation_catchup import mutate_and_project
    from test_visibility_lifecycle import visibility

    from search_platform.indexing.store import claim as claim_index
    from search_platform.indexing.store import process as process_index
    from search_platform.indexing.visibility import claim as claim_visibility
    from search_platform.indexing.visibility import process as process_visibility

    mutate_and_project(fixture, visibility(created, True, "gc-visible"))
    while work := claim_index(fixture["worker"], fixture["tenants"][0], "gc-visible-index"):
        assert process_index(fixture["worker"], fixture["adapter"], work)
    with fixture["admin"].connect() as connection:
        names = (
            connection.execute(
                text(
                    "SELECT physical_index FROM platform.search_generation WHERE tenant_id=:t AND state IN ('building','active')"
                ),
                {"t": fixture["tenants"][0]},
            )
            .scalars()
            .all()
        )
    for name in names:
        fixture["adapter"].refresh(name)
    while work := claim_visibility(fixture["worker"], fixture["tenants"][0], "gc-visible"):
        visible = process_visibility(fixture["worker"], fixture["adapter"], work)
        with fixture["admin"].connect() as connection:
            current = connection.execute(
                text(
                    "SELECT projection_revision FROM platform.item_materialization WHERE tenant_id=:t AND item_id=:item"
                ),
                {"t": fixture["tenants"][0], "item": work["item_id"]},
            ).scalar_one()
        if work["projection_revision"] == current:
            assert visible


def switch_fixture(fixture, target):
    with fixture["admin"].begin() as connection:
        from search_platform.indexing.store import lock_tenant

        lock_tenant(connection, fixture["tenants"][0])
        connection.execute(
            text("""UPDATE platform.search_generation SET state='retained',
          version=version+1,retained_at=clock_timestamp() WHERE tenant_id=:t AND state='active'"""),
            {"t": fixture["tenants"][0]},
        )
        connection.execute(
            text("""UPDATE platform.search_generation SET state='active',
          version=version+1,activated_at=clock_timestamp() WHERE tenant_id=:t AND generation_id=:g"""),
            {"t": fixture["tenants"][0], "g": target},
        )


def test_cleanup_deletes_only_owned_retired_index_preserving_serving_and_history(indexing):
    target, created, source = retired_target(indexing)
    unrelated = generation(indexing)
    publish_current(indexing, created)
    switch_fixture(indexing, unrelated)
    switch_fixture(indexing, source)
    before = history(indexing)
    current = resolve_active_generation(indexing["runtime"], claims(indexing))
    before_search = (
        indexing["client"]
        .get("/v1/search", params={"q": "canonical"}, headers=headers(indexing))
        .json()
    )
    assert before_search["items"]
    response, identifier = request_cleanup(indexing, target["generation_id"])
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "pending"
    assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    result = row(indexing)
    assert result["status"] == "cleaned"
    assert result["deletion_observation"] == "deleted"
    assert result["index_uuid"]
    assert result["identity_verified_at"] and result["completed_at"]
    assert result["execution_serving_fence"] == result["expected_serving_fence"]
    assert indexing["adapter"].request("GET", f"/{target['physical_index']}").status_code == 404
    for identifier_ in (source, unrelated):
        assert (
            indexing["adapter"].request("GET", f"/sp-title-v1-{identifier_.hex}").status_code == 200
        )
    assert states(indexing)[UUID(target["generation_id"])] == "retired"
    assert history(indexing) == before
    assert resolve_active_generation(indexing["runtime"], claims(indexing)) == current
    assert (
        indexing["client"]
        .get("/v1/search", params={"q": "canonical"}, headers=headers(indexing))
        .json()
        == before_search
    )
    replay, _ = request_cleanup(indexing, target["generation_id"], identifier)
    assert replay.status_code == 200 and replay.json()["duplicate"]
    assert replay.json()["status"] == "cleaned"
    assert (
        indexing["client"]
        .get(url(target["generation_id"]), headers=headers(indexing))
        .json()["status"]
        == "cleaned"
    )
    assert cleanup.claim(indexing["worker"], indexing["tenants"][0], "later") is None
    # Every reader uses one connection, even at the runtime pool's full capacity.
    barrier = Barrier(6)
    with ThreadPoolExecutor(max_workers=5) as pool:
        searches = [
            pool.submit(
                search,
                indexing["runtime"],
                indexing["adapter"],
                claims(indexing),
                "canonical",
                after_resolve=lambda _: barrier.wait(10),
            )
            for _ in range(5)
        ]
        barrier.wait(10)
        assert all(
            [item.model_dump() for item in result.result(timeout=15).items]
            == before_search["items"]
            for result in searches
        )


def test_active_retained_building_missing_and_legacy_are_ineligible(indexing):
    target, _, source = retained_target(indexing)
    building = generation(indexing)
    for identifier in (source, building, target["generation_id"]):
        response, _ = request_cleanup(indexing, identifier)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "GENERATION_NOT_RETIRED"
    assert request_cleanup(indexing, uuid4())[0].status_code == 404
    assert request_cleanup(indexing, target["generation_id"], index=1)[0].status_code == 404
    assert request_retirement(indexing, target["generation_id"])[0].status_code == 201
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    assert request_rollback(indexing, target["generation_id"])[0].status_code == 409
    assert _activate(indexing, target["generation_id"]).status_code == 409
    # Legacy source can be retired but its absent ownership tuple is never invented.
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.search_generation SET state='retained',
          version=version+1,retained_at=clock_timestamp() WHERE tenant_id=:t AND generation_id=:g"""),
            {"t": indexing["tenants"][0], "g": source},
        )
    assert request_retirement(indexing, source)[0].status_code == 201
    result, _ = request_cleanup(indexing, source)
    assert result.status_code == 409
    assert result.json()["error"]["code"] == "LEGACY_CLEANUP_NOT_SUPPORTED"


@pytest.mark.parametrize(
    "body", [{"physical_index": "*"}, {"tenant_id": "foreign"}, {"state": "retired"}, [], None]
)
def test_closed_request(indexing, body):
    result = indexing["client"].post(
        url(uuid4()), json=body, headers={**headers(indexing), "Idempotency-Key": str(uuid4())}
    )
    assert result.status_code == 400


def test_concurrent_idempotency_conflicts_and_read_is_side_effect_free(indexing):
    target, _, _ = retired_target(indexing)
    identifier = uuid4()
    assert (
        indexing["client"].get(url(target["generation_id"]), headers=headers(indexing)).status_code
        == 404
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(
                lambda _: request_cleanup(indexing, target["generation_id"], identifier)[0],
                range(8),
            )
        )
    assert sorted(r.status_code for r in results) == [200] * 7 + [202]
    assert {r.json()["cleanup_id"] for r in results} == {str(identifier)}
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 409
    assert request_cleanup(indexing, uuid4(), identifier)[0].status_code == 409
    before = row(indexing)
    assert (
        indexing["client"].get(url(target["generation_id"]), headers=headers(indexing)).status_code
        == 200
    )
    assert row(indexing) == before
    for key in (None, "bad-key"):
        h = headers(indexing)
        if key is not None:
            h["Idempotency-Key"] = key
        assert (
            indexing["client"].post(url(target["generation_id"]), json={}, headers=h).status_code
            == 400
        )


def test_already_absent_converges_from_durable_canonical_ownership(indexing):
    target, _, _ = retired_target(indexing)
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    delete_fixture_indexes(indexing["adapter"], [UUID(target["generation_id"])])
    assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    assert row(indexing)["deletion_observation"] == "already_absent"


@pytest.mark.parametrize("change", ["metadata", "uuid", "alias"])
def test_unexpected_external_identity_fails_without_deleting(indexing, change):
    target, _, _ = retired_target(indexing)
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    work = take(indexing)
    body = owned_body(indexing, target)
    name = target["physical_index"]
    if change == "metadata":
        changed = {**body["mappings"]["_meta"], "tenant_id": "wrong-tenant"}
        assert (
            indexing["adapter"]
            .request("PUT", f"/{name}/_mapping", json={"_meta": changed})
            .status_code
            == 200
        )
    elif change == "alias":
        assert (
            indexing["adapter"]
            .request(
                "POST",
                "/_aliases",
                json={"actions": [{"add": {"index": name, "alias": "gc-test-" + uuid4().hex}}]},
            )
            .status_code
            == 200
        )
    else:

        def pause(stage):
            if stage == "before_delete":
                delete_fixture_indexes(indexing["adapter"], [UUID(target["generation_id"])])
                create_fixture_index(indexing["adapter"], name, body)

        assert not cleanup.process(indexing["worker"], indexing["adapter"], work, checkpoint=pause)
        assert row(indexing)["status"] == "failed"
        assert indexing["adapter"].request("GET", f"/{name}").status_code == 200
        return
    assert not cleanup.process(indexing["worker"], indexing["adapter"], work)
    assert row(indexing)["status"] == "failed"
    assert row(indexing)["last_error_code"] == "CLEANUP_OWNERSHIP_CONFLICT"
    assert indexing["adapter"].request("GET", f"/{name}").status_code == 200


@pytest.mark.parametrize("failure", ["transport", "timeout", "server", "denied", "ambiguous"])
def test_delete_failures_have_durable_metadata_and_safe_retry(indexing, monkeypatch, failure):
    target, _, _ = retired_target(indexing)
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    original = indexing["adapter"].client.request

    def failing(method, path, **kwargs):
        if method == "DELETE":
            if failure == "transport":
                raise httpx.ConnectError("unavailable")
            if failure == "timeout":
                raise httpx.ReadTimeout("timeout")
            code = 503 if failure == "server" else 403 if failure == "denied" else 200
            return httpx.Response(
                code,
                json={"acknowledged": False},
                request=httpx.Request(method, "https://local" + path),
            )
        return original(method, path, **kwargs)

    monkeypatch.setattr(indexing["adapter"].client, "request", failing)
    assert not cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    job = row(indexing)
    assert job["status"] == ("failed" if failure == "denied" else "retry_wait")
    assert job["last_error_code"] and job["last_error_message"]
    assert job["next_attempt_at"] > job["updated_at"]
    assert cleanup.claim(indexing["worker"], indexing["tenants"][0], "early") is None
    assert indexing["adapter"].request("GET", f"/{target['physical_index']}").status_code == 200
    if failure != "denied":
        monkeypatch.setattr(indexing["adapter"].client, "request", original)
        expire(indexing)
        assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
        assert row(indexing)["attempts"] == 2


@pytest.mark.parametrize(
    "stage",
    [
        "before_persistence",
        "after_persistence",
        "before_delete",
        "during_delete",
        "after_delete",
        "before_completion_commit",
        "after_completion",
    ],
)
def test_real_process_crashes_reconcile_external_deletion(indexing, stage):
    target, _, _ = retired_target(indexing)
    identifier = uuid4()
    requesting = stage in ("before_persistence", "after_persistence")
    if not requesting:
        assert request_cleanup(indexing, target["generation_id"], identifier)[0].status_code == 202
    process = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("generation_cleanup_restart_probe.py"))],
        env={
            **os.environ,
            "CLEANUP_MODE": "request" if requesting else "worker",
            "CLEANUP_TOKEN": indexing["tokens"][0],
            "CLEANUP_TENANT": indexing["tenants"][0],
            "CLEANUP_GENERATION": target["generation_id"],
            "CLEANUP_ID": str(identifier),
            "CLEANUP_CRASH_STAGE": stage,
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert process.returncode == 23, process.stderr
    absent = stage in (
        "during_delete",
        "after_delete",
        "before_completion_commit",
        "after_completion",
    )
    assert indexing["adapter"].request("GET", f"/{target['physical_index']}").status_code == (
        404 if absent else 200
    )
    if requesting:
        response, _ = request_cleanup(indexing, target["generation_id"], identifier)
        assert response.status_code == (202 if stage == "before_persistence" else 200)
    if stage != "after_completion":
        assert row(indexing)["status"] != "cleaned"
        expire(indexing)
        assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
        assert row(indexing)["deletion_observation"] == ("already_absent" if absent else "deleted")
    assert row(indexing)["status"] == "cleaned"
    assert states(indexing)[UUID(target["generation_id"])] == "retired"


def test_duplicate_workers_stale_leases_and_expiry_during_delete(indexing):
    target, _, _ = retired_target(indexing)
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    with ThreadPoolExecutor(max_workers=4) as pool:
        claimed = list(
            pool.map(
                lambda n: cleanup.claim(indexing["worker"], indexing["tenants"][0], str(n)),
                range(4),
            )
        )
    assert sum(w is not None for w in claimed) == 1
    old = next(w for w in claimed if w is not None)
    expire(indexing)
    newer = take(indexing)
    assert not cleanup.process(indexing["worker"], indexing["adapter"], old)
    assert not cleanup.retry(indexing["worker"], old, "stale", terminal=True)
    assert indexing["adapter"].request("GET", f"/{target['physical_index']}").status_code == 200
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: cleanup.process(indexing["worker"], indexing["adapter"], newer), range(2)
            )
        )
    assert sorted(results) == [False, True]
    assert not cleanup.process(indexing["worker"], indexing["adapter"], old)
    assert row(indexing)["status"] == "cleaned"


def test_expired_attempt_after_external_delete_cannot_complete(indexing):
    target, _, _ = retired_target(indexing)
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    work = take(indexing, lease=3)

    # Wait on the exact PostgreSQL expiry rather than assuming a race timing.
    def checkpoint(stage):
        if stage == "after_delete":
            with indexing["admin"].connect() as connection:
                connection.execute(
                    text(
                        "SELECT pg_sleep(GREATEST(0,extract(epoch FROM CAST(:expiry AS timestamptz)-clock_timestamp())))"
                    ),
                    {"expiry": work["lease_until"]},
                )
            assert (
                cleanup.claim(indexing["worker"], indexing["tenants"][0], "takeover-during-call")
                is None
            )

    assert not cleanup.process(indexing["worker"], indexing["adapter"], work, checkpoint=checkpoint)
    assert row(indexing)["status"] == "cleaning"
    expire(indexing)
    assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    assert row(indexing)["deletion_observation"] == "already_absent"


def test_unfinished_rollback_blocks_cleanup_until_fenced_terminal(indexing):
    target, _, _ = retained_target(indexing)
    response, identifier = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    assert request_retirement(indexing, target["generation_id"])[0].status_code == 201
    response, _ = request_cleanup(indexing, target["generation_id"])
    assert (
        response.status_code == 409 and response.json()["error"]["code"] == "CLEANUP_NOT_ELIGIBLE"
    )
    assert finish_rollback(indexing, identifier)["status"] == "invalidated"
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202


def test_cleanup_vs_retirement_rollback_activation_and_duplicate_requests(indexing):
    target, _, _ = retired_target(indexing)
    retired = (
        indexing["client"]
        .get(f"/v1/generations/{target['generation_id']}/retirement", headers=headers(indexing))
        .json()
    )
    response, identifier = request_cleanup(indexing, target["generation_id"])
    assert response.status_code == 202
    reached, release = Event(), Event()

    def pause(stage):
        if stage == "before_delete":
            reached.set()
            assert release.wait(10)

    with ThreadPoolExecutor(max_workers=4) as pool:
        deleting = pool.submit(
            cleanup.process,
            indexing["worker"],
            indexing["adapter"],
            take(indexing),
            checkpoint=pause,
        )
        try:
            assert reached.wait(10)
            rollback = pool.submit(request_rollback, indexing, target["generation_id"])
            retirement = pool.submit(
                request_retirement,
                indexing,
                target["generation_id"],
                UUID(retired["retirement_id"]),
            )
            activation = pool.submit(request_activation, indexing)
            assert rollback.result(timeout=10)[0].status_code == 409
            assert retirement.result(timeout=10)[0].status_code == 200
            assert activation.result(timeout=10).status_code == 200
            assert (
                request_cleanup(indexing, target["generation_id"], identifier)[0].status_code == 200
            )
        finally:
            release.set()
        assert deleting.result(timeout=15)
    assert states(indexing)[UUID(target["generation_id"])] == "retired"


def test_inflight_search_is_pinned_until_cleanup_completes(indexing):
    target, created, source = retained_target(indexing)
    response, identifier = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    assert finish_rollback(indexing, identifier)["status"] == "rolled_back"
    publish_current(indexing, created)
    assert search(indexing["runtime"], indexing["adapter"], claims(indexing), "canonical").items
    reached, release = Event(), Event()

    def paused(_):
        reached.set()
        assert release.wait(10)

    with ThreadPoolExecutor(max_workers=2) as pool:
        searching = pool.submit(
            search,
            indexing["runtime"],
            indexing["adapter"],
            claims(indexing),
            "canonical",
            after_resolve=paused,
        )
        try:
            assert reached.wait(10)
            # Return serving to the legacy source with existing operator fixture controls.
            switch_fixture(indexing, source)
            assert request_retirement(indexing, target["generation_id"])[0].status_code == 201
            assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
            deleting = pool.submit(
                cleanup.process, indexing["worker"], indexing["adapter"], take(indexing)
            )
            assert (
                indexing["adapter"].request("GET", f"/{target['physical_index']}").status_code
                == 200
            )
        finally:
            release.set()
        assert searching.result(timeout=15).items
        assert deleting.result(timeout=15)


def test_rls_runtime_privileges_immutable_evidence_and_downgrade_refusal(indexing):
    target, _, _ = retired_target(indexing)
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    assert (
        indexing["client"]
        .post(url(target["generation_id"]), json={}, headers={"Idempotency-Key": str(uuid4())})
        .status_code
        == 401
    )
    assert (
        indexing["client"]
        .post(
            url(target["generation_id"]),
            json={},
            headers={
                "Authorization": "Bearer " + indexing["other"],
                "Idempotency-Key": str(uuid4()),
            },
        )
        .status_code
        == 403
    )
    assert request_cleanup(indexing, target["generation_id"], index=1)[0].status_code == 404
    assert (
        indexing["client"]
        .get(url(target["generation_id"]), headers=headers(indexing, 1))
        .status_code
        == 404
    )
    assert cleanup.claim(indexing["worker"], indexing["tenants"][1], "foreign") is None
    with worker_transaction(indexing["worker"], indexing["tenants"][1]) as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.generation_cleanup")
            ).scalar_one()
            == 0
        )
        assert not connection.execute(
            text("SELECT platform.generation_cleanup_eligible(:tenant,:generation)"),
            {"tenant": indexing["tenants"][0], "generation": target["generation_id"]},
        ).scalar_one()
    with authenticated_transaction(indexing["runtime"], claims(indexing, 1)) as (connection, _):
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.generation_cleanup")
            ).scalar_one()
            == 0
        )
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text(
                "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid='platform.generation_cleanup'::regclass"
            )
        ).scalar_one()
        for role in ("search_app", "search_worker"):
            assert not connection.execute(
                text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=:r"), {"r": role}
            ).scalar_one()
            assert not connection.execute(
                text("SELECT has_table_privilege(:r,'platform.generation_cleanup','DELETE')"),
                {"r": role},
            ).scalar_one()
            assert not connection.execute(
                text(
                    "SELECT has_column_privilege(:r,'platform.generation_cleanup','physical_index','UPDATE')"
                ),
                {"r": role},
            ).scalar_one()
        assert not connection.execute(
            text(
                "SELECT has_table_privilege('search_worker','platform.generation_cleanup','INSERT')"
            )
        ).scalar_one()
        assert not connection.execute(
            text(
                "SELECT has_column_privilege('search_app','platform.generation_cleanup','status','UPDATE')"
            )
        ).scalar_one()
    with pytest.raises(DBAPIError, match="Cleanup authority is immutable"):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.generation_cleanup SET requested_request_id='tamper' WHERE tenant_id=:t"
                ),
                {"t": indexing["tenants"][0]},
            )
    assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    with pytest.raises(DBAPIError, match="Terminal cleanup evidence is immutable"):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.generation_cleanup SET last_error_code='tamper' WHERE tenant_id=:t"
                ),
                {"t": indexing["tenants"][0]},
            )
    spec = importlib.util.spec_from_file_location(
        "cleanup_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0038_durable_physical_index_cleanup.py",
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain durable physical cleanup evidence"):
                    migration.downgrade()
        finally:
            transaction.rollback()


def test_stale_creator_cannot_recreate_after_full_cleanup(indexing, monkeypatch):
    import test_plan_generation_rebuild
    from test_compiled_index_construction import request_index

    original = test_plan_generation_rebuild.take_index_build
    obsolete = []

    def capture_stale(fixture):
        stale = original(fixture)
        # This was a genuinely owned preflight observation before another lease won.
        compiled_index_construction._proof(fixture["worker"], stale)
        obsolete.append(stale)
        with fixture["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.generation_index_construction
              SET lease_until=clock_timestamp()-interval '1 second'
              WHERE tenant_id=:t AND generation_id=:g"""),
                {"t": fixture["tenants"][0], "g": stale["generation_id"]},
            )
        return original(fixture)

    monkeypatch.setattr(test_plan_generation_rebuild, "take_index_build", capture_stale)
    target, _, _ = retired_target(indexing)
    assert len(obsolete) == 1
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))

    def forbidden_create(*args, **kwargs):
        pytest.fail("obsolete construction attempted external creation")

    monkeypatch.setattr(indexing["adapter"], "create_compiled", forbidden_create)
    assert not compiled_index_construction.process(
        indexing["worker"], indexing["adapter"], obsolete[0]
    )
    assert request_index(indexing).status_code == 200
    assert indexing["adapter"].request("GET", f"/{target['physical_index']}").status_code == 404


@pytest.mark.parametrize("aba", [False, True])
def test_serving_change_is_reobserved_under_lock_without_reopening_target(indexing, aba):
    from test_generation_activation import _validated

    from search_platform.indexing.store import claim as claim_index
    from search_platform.indexing.store import process as process_index

    target, _, source = retired_target(indexing)
    while work := claim_index(indexing["worker"], indexing["tenants"][0], "drain-source"):
        assert process_index(indexing["worker"], indexing["adapter"], work)
    candidate, _ = _validated(indexing)
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202

    def change_serving(stage):
        if stage == "before_delete":
            assert _activate(indexing, candidate).status_code == 200
            if aba:
                switch_fixture(indexing, source)

    assert cleanup.process(
        indexing["worker"], indexing["adapter"], take(indexing), checkpoint=change_serving
    )
    result = row(indexing)
    assert result["execution_serving_fence"] != result["expected_serving_fence"]
    assert states(indexing)[UUID(target["generation_id"])] == "retired"
    assert states(indexing)[source if aba else candidate] == "active"


@pytest.mark.parametrize("change", ["version", "epoch", "physical_index", "state"])
def test_retired_target_cannot_mutate_or_reuse_cleanup_authority(indexing, change):
    target, _, source = retired_target(indexing)
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    changes = {
        "version": "version+1",
        "epoch": "epoch+1",
        "physical_index": "'sp-title-v1-'+replace(generation_id::text,'-','')",
        "state": "'active'",
    }
    if change == "physical_index":
        changes[change] = ":index"
    with pytest.raises(DBAPIError):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(
                    f"UPDATE platform.search_generation SET {change}={changes[change]} WHERE tenant_id=:t AND generation_id=:g"
                ),
                {
                    "t": indexing["tenants"][0],
                    "g": target["generation_id"],
                    "index": f"sp-title-v1-{source.hex}",
                },
            )
    work = take(indexing)
    work["physical_index"] = f"sp-title-v1-{source.hex}"
    work["generation_version"] = 12345
    # Worker input is a lease locator, never authority for a physical name/version.
    assert cleanup.process(indexing["worker"], indexing["adapter"], work)
    assert indexing["adapter"].request("GET", f"/sp-title-v1-{source.hex}").status_code == 200


def test_unproved_absence_and_conflicting_delete_response_never_succeed(indexing, monkeypatch):
    target, _, _ = retired_target(indexing)
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    original = indexing["adapter"].request

    def confusing(method, path, **kwargs):
        if method == "GET" and path == "/" + target["physical_index"]:
            return httpx.Response(
                404,
                json={"error": {"type": "index_not_found_exception", "index": "different-index"}},
            )
        return original(method, path, **kwargs)

    monkeypatch.setattr(indexing["adapter"], "request", confusing)
    assert not cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    assert row(indexing)["status"] == "failed"
    assert row(indexing)["last_error_code"] == "CLEANUP_ABSENCE_UNPROVEN"
    assert original("GET", "/" + target["physical_index"]).status_code == 200


def test_missing_retirement_evidence_cannot_authorize_even_an_absent_index(indexing):
    from search_platform.indexing.generations import retire

    target, _, _ = retained_target(indexing)
    retire(indexing["admin"], indexing["tenants"][0], UUID(target["generation_id"]))
    delete_fixture_indexes(indexing["adapter"], [UUID(target["generation_id"])])
    response, _ = request_cleanup(indexing, target["generation_id"])
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CLEANUP_NOT_ELIGIBLE"
    assert (
        indexing["client"].get(url(target["generation_id"]), headers=headers(indexing)).status_code
        == 404
    )


def test_database_rejects_stale_request_serving_fence(indexing, monkeypatch):
    target, _, _ = retired_target(indexing)
    monkeypatch.setattr(
        cleanup.serving_baseline, "serving_fence", lambda *args: ("sha256:" + "0" * 64, None)
    )
    with pytest.raises(DBAPIError, match="Cleanup authority provenance is incoherent"):
        cleanup.request(
            indexing["runtime"],
            claims(indexing),
            UUID(target["generation_id"]),
            uuid4(),
            "stale-fence",
        )
    assert (
        indexing["client"].get(url(target["generation_id"]), headers=headers(indexing)).status_code
        == 404
    )
    assert indexing["adapter"].request("GET", f"/{target['physical_index']}").status_code == 200


def test_lease_expiry_during_external_proof_prevents_delete_start(indexing, monkeypatch):
    target, _, _ = retired_target(indexing)
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    work = take(indexing, lease=3)
    original = indexing["adapter"].observe_cleanup_index
    count = 0

    def slow_proof(*args):
        nonlocal count
        count += 1
        result = original(*args)
        if count == 3:
            with indexing["admin"].connect() as connection:
                connection.execute(
                    text(
                        "SELECT pg_sleep(GREATEST(0,extract(epoch FROM CAST(:expiry AS timestamptz)-clock_timestamp())))"
                    ),
                    {"expiry": work["lease_until"]},
                )
        return result

    monkeypatch.setattr(indexing["adapter"], "observe_cleanup_index", slow_proof)
    assert not cleanup.process(indexing["worker"], indexing["adapter"], work)
    assert count == 3
    assert row(indexing)["status"] == "cleaning" and row(indexing)["completed_at"] is None
    assert indexing["adapter"].request("GET", f"/{target['physical_index']}").status_code == 200
    monkeypatch.setattr(indexing["adapter"], "observe_cleanup_index", original)
    assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    assert row(indexing)["deletion_observation"] == "deleted"


def test_unfinished_reconciliation_blocks_cleanup_until_superseded(indexing):
    from search_platform.reconciliation import store as reconciliation

    target, _, source = retained_target(indexing)
    switch_fixture(indexing, target["generation_id"])
    try:
        assert (
            reconciliation.request_items(
                indexing["worker"], indexing["tenants"][0], "source", ["same-item"]
            )
            == 1
        )
        switch_fixture(indexing, source)
        assert request_retirement(indexing, target["generation_id"])[0].status_code == 201
        response, _ = request_cleanup(indexing, target["generation_id"])
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "CLEANUP_NOT_ELIGIBLE"
        work = reconciliation.claim(indexing["worker"], indexing["tenants"][0], "retired-reconcile")
        assert work is not None
        assert reconciliation.evaluate(indexing["worker"], indexing["adapter"], work)
        with indexing["admin"].connect() as connection:
            assert (
                connection.execute(
                    text("SELECT state FROM platform.reconciliation_work WHERE tenant_id=:t"),
                    {"t": indexing["tenants"][0]},
                ).scalar_one()
                == "superseded"
            )
        assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
        assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    finally:
        with indexing["admin"].begin() as connection:
            connection.execute(
                text("DELETE FROM platform.reconciliation_work WHERE tenant_id=:t"),
                {"t": indexing["tenants"][0]},
            )


@pytest.mark.parametrize("loss", ["transport", "unacknowledged", "server"])
@pytest.mark.parametrize("effect", ["deleted", "surviving", "replacement"])
def test_uncertain_cleanup_delete_requires_exact_readback(indexing, monkeypatch, loss, effect):
    from test_generation_abandonment import abandon
    from test_plan_generation_rebuild import complete_compiled_index

    target = complete_compiled_index(indexing)
    body = owned_body(indexing, target)
    name = target["physical_index"]
    assert abandon(indexing, target["generation_id"]).status_code == 201
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    original = indexing["adapter"].client.request
    deletes = []
    delivered = []
    preparing = False

    def lose_response(method, path, **kwargs):
        nonlocal preparing
        if not preparing and method == "DELETE" and path == "/" + name:
            deletes.append(path)
            preparing = True
            try:
                if effect != "surviving":
                    delete_fixture_indexes(indexing["adapter"], [UUID(target["generation_id"])])
                if effect == "replacement":
                    create_fixture_index(indexing["adapter"], name, body)
            finally:
                preparing = False
            delivered.append(True)
            if loss == "transport":
                raise httpx.ReadTimeout("lost delete acknowledgement")
            return httpx.Response(503 if loss == "server" else 200, json={"acknowledged": False})
        return original(method, path, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(indexing["adapter"].client, "request", lose_response)
        assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing)) is (
            effect == "deleted"
        )
        assert deletes == ["/" + name] and delivered == [True]
        job = row(indexing)
        assert (
            job["status"]
            == {"deleted": "cleaned", "surviving": "retry_wait", "replacement": "failed"}[effect]
        )
        if effect == "deleted":
            assert job["deletion_observation"] == "deleted" and job["completed_at"]
        else:
            assert original("GET", "/" + name).status_code == 200
            if effect == "replacement":
                assert job["last_error_code"] == "CLEANUP_OWNERSHIP_CONFLICT"
            else:
                assert cleanup.claim(indexing["worker"], indexing["tenants"][0], "early") is None
