import logging
import multiprocessing
import os
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from generation_test_support import activate_legacy_fixture as activate
from generation_test_support import observe_fixture_primary_reads
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import post
from test_acceptance import setup as setup
from test_projection import claim as projection_claim
from test_projection import finish, revision_two, rows, started_processes
from test_projection import projection as projection

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import convert, index_name
from search_platform.indexing.generations import create, retire, seed
from search_platform.indexing.store import claim, process
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import worker_transaction


@pytest.fixture
def indexing(projection):
    adapter = OpenSearch(Settings())
    try:
        adapter.ready()
        projection["adapter"] = adapter
        yield projection
    finally:
        try:
            cleanup_indexes(projection, adapter)
        finally:
            adapter.close()


def cleanup_indexes(projection, adapter):
    params = {"a": projection["tenants"][0], "b": projection["tenants"][1]}
    with projection["admin"].connect() as connection:
        generations = list(
            connection.execute(
                text(
                    "SELECT generation_id FROM platform.search_generation WHERE tenant_id IN (:a,:b)"
                ),
                params,
            ).scalars()
        )
    try:
        cleanup_generation_rows(projection)
    finally:
        delete_fixture_indexes(adapter, generations)


def cleanup_generation_rows(projection):
    with projection["admin"].begin() as connection:
        params = {"a": projection["tenants"][0], "b": projection["tenants"][1]}
        for private_table in ("indexed_search_session", "search_request_lease"):
            connection.execute(
                text(f"DELETE FROM platform.{private_table} WHERE tenant_id IN (:a,:b)"),
                params,
            )
        # Plan-bound identities point to plans, while historical plan evidence can
        # point through a serving baseline to another generation. Remove only the
        # constructed, still-unexecuted fixture rows before the older cleanup order.
        connection.execute(
            text("DELETE FROM platform.generation_cleanup WHERE tenant_id IN (:a,:b)"), params
        )
        connection.execute(
            text("DELETE FROM platform.generation_abandonment WHERE tenant_id IN (:a,:b)"), params
        )
        connection.execute(
            text("DELETE FROM platform.generation_retirement WHERE tenant_id IN (:a,:b)"), params
        )
        connection.execute(
            text("DELETE FROM platform.generation_rollback WHERE tenant_id IN (:a,:b)"), params
        )
        for table in (
            "plan_generation_activation_attempt",
            "generation_activation",
            "generation_validation_attempt",
            "generation_catchup_attempt",
            "visibility_transition",
            "visibility_progress",
            "visibility_work",
            "index_transition",
            "index_progress",
            "index_work",
            "generation_rebuild_item",
            "generation_rebuild",
        ):
            connection.execute(
                text(f"""DELETE FROM platform.{table} t USING platform.search_generation g
                  WHERE (t.placement_bucket,t.tenant_id,t.generation_id)=
                    (g.placement_bucket,g.tenant_id,g.generation_id)
                    AND g.tenant_id IN (:a,:b) AND g.generation_plan_id IS NOT NULL"""),
                params,
            )
        connection.execute(
            text("""DELETE FROM platform.generation_index_construction
              WHERE tenant_id IN (:a,:b)"""),
            params,
        )
        connection.execute(
            text("""DELETE FROM platform.generation_transition t
              USING platform.search_generation g
              WHERE (t.placement_bucket,t.tenant_id,t.generation_id)=
                (g.placement_bucket,g.tenant_id,g.generation_id)
                AND g.tenant_id IN (:a,:b) AND g.generation_plan_id IS NOT NULL"""),
            params,
        )
        connection.execute(
            text("""DELETE FROM platform.search_generation
              WHERE tenant_id IN (:a,:b) AND generation_plan_id IS NOT NULL"""),
            params,
        )
        for table in (
            "plan_generation_activation_attempt",
            "generation_index_construction",
            "generation_plan",
            "serving_compatibility_analysis",
            "serving_baseline",
            "generation_activation",
            "visibility_transition",
            "visibility_progress",
            "visibility_work",
            "index_transition",
            "index_progress",
            "index_work",
            "generation_validation_attempt",
            "generation_catchup_attempt",
            "generation_rebuild_item",
            "generation_rebuild",
            "reconciliation_work",
            "reconciliation_cursor",
            "generation_transition",
            "search_generation",
        ):
            connection.execute(
                text(f"DELETE FROM platform.{table} WHERE tenant_id IN (:a,:b)"), params
            )


def delete_fixture_indexes(adapter, generations):
    errors = []
    for generation in set(generations):
        name = index_name(generation)
        try:
            resource = adapter.request("GET", "/" + name)
            assert resource.status_code in (200, 404), (name, resource.status_code)
            expected_uuid = None
            if resource.status_code == 200:
                payload = resource.json()
                assert set(payload) == {name}
                expected_uuid = payload[name]["settings"]["index"]["uuid"]
                assert isinstance(expected_uuid, str) and expected_uuid
            for attempt in range(3):
                if attempt:
                    # An uncertain deletion can be resubmitted only after proving
                    # this concrete incarnation again before another DELETE.
                    resource = adapter.request("GET", "/" + name)
                    if resource.status_code == 404:
                        break
                    assert resource.status_code == 200 and expected_uuid is not None
                    assert set(resource.json()) == {name}
                    assert resource.json()[name]["settings"]["index"]["uuid"] == expected_uuid
                pending = None
                try:
                    response = adapter.request("DELETE", "/" + name)
                except EngineFailure as failure:
                    if failure.code != "ENGINE_UNAVAILABLE" or failure.terminal:
                        raise
                    pending = failure
                else:
                    queued_timeout = (
                        response.status_code == 503
                        and response.json().get("error", {}).get("type")
                        == "process_cluster_event_timeout_exception"
                    )
                    assert queued_timeout or response.status_code in (200, 404), (
                        name,
                        response.status_code,
                    )
                    if queued_timeout or (
                        response.status_code == 200
                        and response.json().get("acknowledged") is not True
                    ):
                        pending = EngineFailure("ENGINE_UNAVAILABLE")
                if pending is None:
                    break
                logging.getLogger(__name__).warning(
                    "fixture_delete_uncertain index=%s uuid=%s attempt=%s",
                    name,
                    expected_uuid,
                    attempt + 1,
                )
                if fixture_index_absent(adapter, name):
                    break
                if attempt == 2:
                    raise pending
                # A new attempt is permitted only after proving the original
                # physical incarnation again at the top of the loop.
                time.sleep(2**attempt)
            assert adapter.request("HEAD", "/" + name).status_code == 404, name
        except Exception as exc:
            exc.add_note("Fixture index: " + name)
            errors.append(exc)
    if errors:
        raise ExceptionGroup("Fixture index cleanup failed", errors)


def create_fixture_index(adapter, name, body, *, allow_aliases=False):
    """Prove intended structure; retry only an absent, rejected cluster task."""
    for attempt in range(3):
        queued_timeout = False
        try:
            response = adapter.request("PUT", f"/{name}", json=body)
        except EngineFailure as failure:
            if failure.code != "ENGINE_UNAVAILABLE" or failure.terminal:
                raise
        else:
            queued_timeout = (
                response.status_code == 503
                and response.json().get("error", {}).get("type")
                == "process_cluster_event_timeout_exception"
            )
            existing = (
                response.status_code == 400
                and response.json().get("error", {}).get("type")
                == "resource_already_exists_exception"
            )
            assert queued_timeout or existing or response.status_code in (200, 201), response.text
        if queued_timeout:
            resource = adapter.request("GET", "/" + name)
            assert resource.status_code in (200, 404), (name, resource.status_code)
            if resource.status_code == 404:
                error = resource.json().get("error", {})
                assert (
                    error.get("type") == "index_not_found_exception" and error.get("index") == name
                )
            if resource.status_code == 404 and attempt < 2:
                logging.getLogger(__name__).warning(
                    "fixture_create_queue_timeout index=%s attempt=%s", name, attempt + 1
                )
                time.sleep(2**attempt)
                continue
        # Existing or possibly committed requests are read back, never blindly
        # replaced. Metadata and primary readiness each keep their own budget.
        observe_fixture_index(adapter, name, body, allow_aliases=allow_aliases)
        return


def observe_fixture_index(adapter, name, body, *, allow_aliases=False):
    """Prove one test-owned resource has the intended exact preparation state."""

    def verify():
        try:
            adapter.verify_compiled(name, body, require_empty=False)
        except EngineFailure as failure:
            if failure.code == "GENERATION_ALIAS_EXPOSURE" and allow_aliases:
                aliases = adapter.request("GET", f"/{name}/_alias")
                assert aliases.status_code == 200
                assert aliases.json()[name]["aliases"] == body["aliases"]
                return
            # A replica-count corruption fixture deliberately creates an
            # unassigned replica on one node. Ownership/mapping/settings were
            # proved before the health check; replica readiness is tested below.
            if failure.code != "GENERATION_REPLICAS_UNAVAILABLE" or not int(
                body["settings"].get("number_of_replicas", 0)
            ):
                raise

    # This is asynchronous fixture preparation, not an assertion about one
    # worker attempt or acknowledgement latency. This phase sends no PUT and
    # retry only exact read-back readiness, with bounded normal backoff. Keep
    # terminal drift fatal and preserve every transient preparation observation.
    for attempt in range(3):
        try:
            adapter._verify_uncertain_create(name, EngineFailure("ENGINE_UNAVAILABLE"), verify)
            break
        except EngineFailure as failure:
            print(
                "Fixture index readiness",
                {
                    "index": name,
                    "attempt": attempt + 1,
                    "code": failure.code,
                    "terminal": failure.terminal,
                },
                flush=True,
            )
            if failure.code != "ENGINE_UNAVAILABLE" or failure.terminal or attempt == 2:
                raise
            time.sleep(2**attempt)
    observe_fixture_primary_reads(adapter, name)


def finish_fixture_construction(fixture, work):
    """Drive normal leased retries for asynchronous fixture preparation only."""
    from search_platform.configuration import compiled_index_construction as construction

    for attempt in range(3):
        if construction.process(fixture["worker"], fixture["adapter"], work):
            return True
        with fixture["admin"].connect() as connection:
            state = dict(
                connection.execute(
                    text("""SELECT status,last_error_code,
                  GREATEST(0,extract(epoch FROM next_attempt_at-clock_timestamp())) AS wait
                  FROM platform.generation_index_construction
                  WHERE tenant_id=:tenant_id AND generation_id=:generation_id"""),
                    work,
                )
                .mappings()
                .one()
            )
        print(
            "Fixture construction retry",
            {"generation": str(work["generation_id"]), "attempt": attempt + 1, **state},
            flush=True,
        )
        if (
            state["status"] != "retry_wait"
            or state["last_error_code"] != "ENGINE_UNAVAILABLE"
            or attempt == 2
        ):
            return False
        time.sleep(float(state["wait"]))
        claimed = construction.claim(
            fixture["worker"], fixture["tenants"][0], "fixture-constructor"
        )
        if claimed is None or claimed["generation_id"] != work["generation_id"]:
            return False
        work = claimed
    return False


def fixture_index_absent(adapter, name):
    # A timed-out DELETE may still be committing when its first HEAD arrives.
    # Re-read only; never submit another deletion or accept a surviving index.
    for readiness in range(3):
        for attempt in range(3):
            status = adapter.request("HEAD", "/" + name).status_code
            if status == 404:
                return True
            if status != 200:
                return False
            if attempt < 2:
                time.sleep(0.1 * (attempt + 1))
        logging.getLogger(__name__).warning(
            "fixture_delete_pending index=%s readiness_pass=%s", name, readiness + 1
        )
        if readiness < 2:
            time.sleep(2**readiness)
    return False


def generation(f, tenant=None, identifier=None):
    from generation_test_support import prepare_legacy_fixture

    tenant = tenant or f["tenants"][0]
    identifier = create(f["admin"], tenant, identifier)
    prepare_legacy_fixture(f["worker"], f["adapter"], tenant, identifier)
    seed(f["worker"], tenant, identifier)
    return identifier


def materialize(f):
    accepted = post(f)
    assert accepted.status_code == 202, accepted.text
    finish(f, projection_claim(f))
    return accepted.json()


def take(f, lease=30):
    work = claim(f["worker"], f["tenants"][0], "test-indexer", lease)
    assert work is not None
    return work


def document(work):
    return convert(
        work["materialization"],
        work["tenant_id"],
        work["item_id"],
        work["incarnation"],
        work["canonical_revision"],
        work["projection_revision"],
        work["materialization_hash"],
    )


def make_due(f):
    with f["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.index_work SET next_attempt_at=clock_timestamp() WHERE tenant_id=:tenant"
            ),
            {"tenant": f["tenants"][0]},
        )


def test_indexed_receipt_and_duplicate(indexing):
    f = indexing
    gen = generation(f)
    accepted = materialize(f)
    work = take(f)
    assert process(f["worker"], f["adapter"], work)
    stored = f["adapter"].get(gen, f["tenants"][0], "same-item")
    assert stored["_version"] == 1 and stored["_source"] == document(work)
    assert rows(f, "item_materialization")[0]["indexing_state"] == "indexed"
    assert rows(f, "index_work")[0]["state"] == "completed"
    # Replay after HTTP success: strict external conflict must prove the original content.
    assert f["adapter"].write(gen, document(work)) == 1
    assert not process(f["worker"], f["adapter"], work)
    assert len(rows(f, "index_progress")) == 1
    receipt = (
        f["client"]
        .get(accepted["progress_url"], headers={"Authorization": f"Bearer {f['tokens'][0]}"})
        .json()
    )
    assert receipt["indexing"] == {
        "status": "indexed",
        "required_generations": [str(gen)],
        "completed_generations": [str(gen)],
        "visible_at": None,
    }
    activate(f["admin"], f["tenants"][0], gen)


def test_stale_revision_and_equal_revision_conflict(indexing):
    f = indexing
    gen = generation(f)
    materialize(f)
    old = take(f)
    revision_two(f)
    finish(f, projection_claim(f))
    new = take(f)
    assert new["projection_revision"] == 2
    assert process(f["worker"], f["adapter"], new)
    assert process(f["worker"], f["adapter"], old)
    assert f["adapter"].get(gen, f["tenants"][0], "same-item")["_source"]["title"] == "New title"
    assert rows(f, "index_progress")[0]["projection_revision"] == 2
    conflicting = {**document(new), "title": "corrupt"}
    with pytest.raises(EngineFailure, match="VERSION_CONTENT_CONFLICT"):
        f["adapter"].write(gen, conflicting)


def test_generation_isolation_rebuild_and_retirement(indexing):
    f = indexing
    first = generation(f)
    materialize(f)
    assert process(f["worker"], f["adapter"], take(f))
    activate(f["admin"], f["tenants"][0], first)
    second = generation(f)
    assert f["adapter"].get(second, f["tenants"][0], "same-item") is None
    with pytest.raises(ValueError, match="caught up"):
        activate(f["admin"], f["tenants"][0], second)
    assert process(f["worker"], f["adapter"], take(f))
    activate(f["admin"], f["tenants"][0], second)
    assert f["adapter"].get(first, f["tenants"][0], "same-item")["_version"] == 1
    assert f["adapter"].get(second, f["tenants"][0], "same-item")["_version"] == 1
    assert rows(f, "index_progress")[0]["projection_revision"] == 1
    with worker_transaction(f["worker"], f["tenants"][0]) as connection:
        states = dict(
            connection.execute(
                text("SELECT generation_id,state FROM platform.search_generation")
            ).all()
        )
    assert states[first] == "retired" and states[second] == "active"


def test_tenant_isolation_in_shared_generation(indexing):
    f = indexing
    gen = generation(f)
    generation(f, f["tenants"][1], gen)
    materialize(f)
    assert process(f["worker"], f["adapter"], take(f))
    assert post(f, token=f["tokens"][1]).status_code == 202
    from search_platform.projection.store import claim_work, complete_work, read_snapshot

    work = claim_work(f["worker"], f["tenants"][1], "tenant-b", 30)
    complete_work(f["worker"], work, read_snapshot(f["worker"], work))
    other = claim(f["worker"], f["tenants"][1], "tenant-b")
    assert process(f["worker"], f["adapter"], other)
    a = f["adapter"].get(gen, f["tenants"][0], "same-item")
    b = f["adapter"].get(gen, f["tenants"][1], "same-item")
    assert a["_id"] != b["_id"]
    with worker_transaction(f["worker"], f["tenants"][0]) as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.index_progress WHERE tenant_id=:other"),
                {"other": f["tenants"][1]},
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text(
                    "UPDATE platform.index_work SET last_error_code='forbidden' WHERE tenant_id=:other"
                ),
                {"other": f["tenants"][1]},
            ).rowcount
            == 0
        )


def test_concurrent_claims_and_retired_lease(indexing):
    f = indexing
    gen = generation(f)
    materialize(f)
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(lambda i: claim(f["worker"], f["tenants"][0], str(i)), range(4)))
    owned = [work for work in claims if work]
    assert len(owned) == 1
    retire(f["admin"], f["tenants"][0], gen)
    assert not process(f["worker"], f["adapter"], owned[0])
    assert rows(f, "index_progress") == []
    assert rows(f, "index_work")[0]["state"] == "cancelled"


def crash_after_http(url, tenant):
    engine = build_engine(Settings(database_url=SecretStr(url)))
    adapter = OpenSearch(Settings())
    work = claim(engine, tenant, "crashing-process", 1)
    assert work is not None
    process(engine, adapter, work, after_write=lambda: os._exit(23))
    raise SystemExit(2)


def test_worker_process_restart_after_engine_ack(indexing):
    f = indexing
    gen = generation(f)
    materialize(f)
    child = multiprocessing.get_context("spawn").Process(
        target=crash_after_http, args=(os.environ["TEST_WORKER_URL"], f["tenants"][0])
    )
    with started_processes([child]):
        child.join(30)
        assert child.exitcode == 23
    assert f["adapter"].get(gen, f["tenants"][0], "same-item")["_version"] == 1
    assert rows(f, "index_progress") == []
    time.sleep(1.1)
    work = take(f)
    assert work["attempts"] == 2
    assert process(f["worker"], f["adapter"], work)
    assert rows(f, "item_materialization")[0]["indexing_state"] == "indexed"


def test_actual_postgresql_commit_failure_after_engine_ack(indexing):
    f = indexing
    gen = generation(f)
    materialize(f)
    # Deferred constraint trigger executes at COMMIT, after HTTP and progress SQL succeed.
    with f["admin"].begin() as connection:
        connection.execute(
            text("""CREATE FUNCTION platform.test_index_commit_failure() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN IF current_setting('test.fail_index_commit',true)='yes' THEN RAISE EXCEPTION 'injected commit failure'; END IF; RETURN NEW; END $$""")
        )
        connection.execute(
            text("""CREATE CONSTRAINT TRIGGER test_index_commit_failure AFTER INSERT OR UPDATE ON platform.index_progress
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION platform.test_index_commit_failure()""")
        )
    # Set a transaction-local failure switch through a real SQL checkpoint on finish's connection.
    from sqlalchemy import event

    def arm(connection):
        connection.execute(text("SELECT set_config('test.fail_index_commit','yes',true)"))

    event.listen(f["worker"], "begin", arm)
    try:
        assert not process(f["worker"], f["adapter"], take(f))
    finally:
        event.remove(f["worker"], "begin", arm)
        with f["admin"].begin() as connection:
            connection.execute(
                text("DROP TRIGGER test_index_commit_failure ON platform.index_progress")
            )
            connection.execute(text("DROP FUNCTION platform.test_index_commit_failure()"))
    assert f["adapter"].get(gen, f["tenants"][0], "same-item")["_version"] == 1
    assert rows(f, "index_progress") == []
    assert rows(f, "item_materialization")[0]["indexing_state"] == "pending"
    assert rows(f, "index_work")[0]["state"] == "retry_wait"
    make_due(f)
    assert process(f["worker"], f["adapter"], take(f))


def test_missing_index_quarantined_without_false_progress(indexing):
    f = indexing
    gen = generation(f)
    materialize(f)
    delete_fixture_indexes(f["adapter"], [gen])
    assert not process(f["worker"], f["adapter"], take(f))
    work = rows(f, "index_work")[0]
    assert work["state"] == "quarantined" and work["last_error_code"] == "GENERATION_INDEX_MISSING"
    assert rows(f, "index_progress") == []
    assert rows(f, "canonical_item")[0]["head_revision"] == 1


def test_database_permissions(indexing):
    f = indexing
    gen = generation(f)
    materialize(f)
    with pytest.raises(DBAPIError):
        with f["runtime"].begin() as connection:
            connection.execute(text("DELETE FROM platform.index_work"))
    with pytest.raises(DBAPIError):
        with worker_transaction(f["worker"], f["tenants"][0]) as connection:
            connection.execute(text("UPDATE platform.index_work SET materialization='{}'"))
    with pytest.raises(DBAPIError):
        with worker_transaction(f["worker"], f["tenants"][0]) as connection:
            connection.execute(
                text(
                    "UPDATE platform.search_generation SET state='active',version=version+1 WHERE generation_id=:generation"
                ),
                {"generation": gen},
            )
