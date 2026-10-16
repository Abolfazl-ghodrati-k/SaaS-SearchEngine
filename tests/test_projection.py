import hashlib
import json
import multiprocessing
import os
from contextlib import contextmanager
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import body, post
from test_acceptance import setup as setup

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.projection.store import (
    LeaseLost,
    ProjectionFailure,
    claim_work,
    complete_work,
    read_snapshot,
    renew_claim,
    retry_work,
    worker_transaction,
)
from search_platform.projection.worker import process_claim


@pytest.fixture
def projection(setup):
    worker_settings = Settings(database_url=SecretStr(os.environ["TEST_WORKER_URL"]))
    engine = build_engine(worker_settings)
    setup.update(worker=engine, worker_settings=worker_settings)
    yield setup
    try:
        with setup["admin"].begin() as connection:
            connection.execute(
                text("DELETE FROM platform.projection_transition WHERE tenant_id IN (:a,:b)"),
                {"a": setup["tenants"][0], "b": setup["tenants"][1]},
            )
            connection.execute(
                text("DELETE FROM platform.item_materialization WHERE tenant_id IN (:a,:b)"),
                {"a": setup["tenants"][0], "b": setup["tenants"][1]},
            )
    finally:
        engine.dispose()


def rows(fixture, table):
    with fixture["admin"].connect() as connection:
        return (
            connection.execute(
                text(f"SELECT * FROM platform.{table} WHERE tenant_id=:tenant ORDER BY item_id"),
                {"tenant": fixture["tenants"][0]},
            )
            .mappings()
            .all()
        )


def claim(fixture, name="worker-a", lease=30):
    return claim_work(fixture["worker"], fixture["tenants"][0], name, lease)


def finish(fixture, work):
    return complete_work(fixture["worker"], work, read_snapshot(fixture["worker"], work))


def due_now(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.outbox SET next_attempt_at=clock_timestamp() WHERE tenant_id=:tenant"
            ),
            {"tenant": fixture["tenants"][0]},
        )


def child_process(database_url, tenant, crash=False):
    # A genuinely separate OS process with its own pool and PostgreSQL connection.
    settings = Settings(database_url=SecretStr(database_url))
    engine = build_engine(settings)
    try:
        work = claim_work(engine, tenant, str(uuid4()), 1 if crash else 30)
        if work is None:
            raise SystemExit(3)
        if crash:
            os._exit(23)  # Abrupt death after durable claim, no cleanup/lease release.
        if not process_claim(engine, work, settings):
            raise SystemExit(2)
    finally:
        engine.dispose()


@contextmanager
def started_processes(processes):
    """Own every child and its sentinel, including partial startup and assertion failures."""
    try:
        for process in processes:
            process.start()
        yield
    finally:
        # Stop all siblings before waiting for any of them. None may outlive fixture teardown.
        for process in processes:
            if process.pid is not None and process.is_alive():
                process.kill()
        for process in processes:
            if process.pid is not None:
                process.join()
            process.close()


def test_spawned_children_are_cleaned_up_on_parent_failure():
    ctx = multiprocessing.get_context("spawn")
    blocked = ctx.Event()
    processes = [ctx.Process(target=blocked.wait) for _ in range(4)]
    with pytest.raises(RuntimeError, match="parent failed"):
        with started_processes(processes):
            pids = {process.pid for process in processes}
            raise RuntimeError("parent failed")
    assert not pids.intersection(child.pid for child in multiprocessing.active_children())
    for process in processes:
        with pytest.raises(ValueError, match="closed"):
            process.is_alive()


def test_spawned_children_are_cleaned_up_on_partial_start(monkeypatch):
    ctx = multiprocessing.get_context("spawn")
    blocked = ctx.Event()
    processes = [ctx.Process(target=blocked.wait) for _ in range(4)]
    pids = set()

    def fail_start():
        pids.add(processes[0].pid)
        raise RuntimeError("start failed")

    monkeypatch.setattr(processes[1], "start", fail_start)
    with pytest.raises(RuntimeError, match="start failed"):
        with started_processes(processes):
            pytest.fail("Partial startup must propagate its error")
    assert not pids.intersection(child.pid for child in multiprocessing.active_children())
    for process in processes:
        with pytest.raises(ValueError, match="closed"):
            process.is_alive()


def revision_two(fixture):
    """Privileged future-state fixture only: do not expose a new mutation endpoint.

    Canonical revision 2 plus its receipt/journal/work are created in one real transaction.
    """
    tenant = fixture["tenants"][0]
    normalized = json.dumps({"fixture": "revision-two", "title": "New title"}, sort_keys=True)
    params = {
        "tenant": tenant,
        "receipt": uuid4(),
        "work": uuid4(),
        "hash": "sha256:" + hashlib.sha256(normalized.encode()).hexdigest(),
        "request": normalized,
    }
    with fixture["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.canonical_item SET head_revision=2,domain_revision=2, "
                "metadata='{" + '"title":"New title"' + "}' WHERE tenant_id=:tenant"
            ),
            params,
        )
        connection.execute(
            text("""INSERT INTO platform.mutation_receipt
            (placement_bucket,tenant_id,source_id,receipt_id,event_id,normalized_hash,item_id,incarnation,
             head_revision,domain_revision,scope_epoch,accepted_at,request_id,principal_id)
            SELECT placement_bucket,tenant_id,source_id,:receipt,'revision-two',:hash,item_id,incarnation,
                   2,2,scope_epoch,clock_timestamp(),'revision-two-fixture',principal_id
            FROM platform.mutation_receipt WHERE tenant_id=:tenant AND event_id='same-event'"""),
            params,
        )
        connection.execute(
            text("""INSERT INTO platform.mutation_journal
            (placement_bucket,tenant_id,source_id,receipt_id,accepted_at,normalized_request,normalized_hash,principal_id,request_id)
            SELECT placement_bucket,tenant_id,source_id,receipt_id,accepted_at,CAST(:request AS jsonb),normalized_hash,principal_id,request_id
            FROM platform.mutation_receipt WHERE tenant_id=:tenant AND receipt_id=:receipt"""),
            params,
        )
        connection.execute(
            text("""INSERT INTO platform.outbox
            (placement_bucket,tenant_id,source_id,work_id,receipt_id,kind,item_id,incarnation,target_head_revision,placement_epoch,created_at)
            SELECT r.placement_bucket,r.tenant_id,r.source_id,:work,r.receipt_id,'item_projection_requested',r.item_id,r.incarnation,2,t.placement_epoch,clock_timestamp()
            FROM platform.mutation_receipt r JOIN platform.tenant t USING (tenant_id)
            WHERE r.tenant_id=:tenant AND r.receipt_id=:receipt"""),
            params,
        )
    return params["work"]


def test_success_and_receipt_progress(projection):
    accepted = post(projection).json()
    work = claim(projection)
    assert work is not None
    assert rows(projection, "outbox")[0]["state"] == "processing"
    assert finish(projection, work) == 1
    materialized = rows(projection, "item_materialization")[0]
    assert materialized["document"]["metadata"] == body()["payload"]
    assert materialized["document"]["lifecycle"] == "unpublished"
    assert materialized["source_head_revision"] == materialized["projection_revision"] == 1
    assert materialized["indexing_state"] == "pending"
    assert rows(projection, "outbox")[0]["state"] == "completed"
    receipt = (
        projection["client"]
        .get(
            accepted["progress_url"], headers={"Authorization": f"Bearer {projection['tokens'][0]}"}
        )
        .json()
    )
    assert receipt["acceptance"] == "accepted"
    assert receipt["projection"]["status"] == "complete"
    assert receipt["projection"]["revision"] == 1
    assert receipt["projection"]["completed_at"] is not None
    assert receipt["indexing"]["status"] == "pending"


def test_multiple_worker_processes(projection):
    assert post(projection).status_code == 202
    ctx = multiprocessing.get_context("spawn")
    processes = [
        ctx.Process(
            target=child_process, args=(os.environ["TEST_WORKER_URL"], projection["tenants"][0])
        )
        for _ in range(4)
    ]
    with started_processes(processes):
        for process in processes:
            process.join(20)
            assert not process.is_alive(), f"Worker process {process.pid} did not finish"
        assert sorted(p.exitcode for p in processes) == [0, 3, 3, 3]
    assert len(rows(projection, "item_materialization")) == 1
    assert rows(projection, "outbox")[0]["attempts"] == 1


def test_skip_locked_claims_do_not_block(projection):
    assert post(projection).status_code == 202
    with worker_transaction(projection["worker"], projection["tenants"][0]) as connection:
        connection.execute(text("SELECT work_id FROM platform.outbox FOR UPDATE")).all()
        assert claim(projection, "another") is None
    assert claim(projection, "another") is not None


def test_fifo_claim_skips_future_retry_and_live_lease_then_recovers_expired_work(projection):
    f = projection
    for identifier in ("oldest", "future", "due"):
        assert (
            post(
                f, body(event_id=identifier, entity={"type": "item", "id": identifier})
            ).status_code
            == 202
        )
    oldest = claim(f)
    assert oldest.item_id == "oldest"
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.outbox SET state='retry_wait',next_attempt_at=clock_timestamp()+interval '1 hour' WHERE tenant_id=:t AND item_id='future'"
            ),
            {"t": f["tenants"][0]},
        )
    due = claim(f)
    assert due.item_id == "due"
    assert finish(f, due) == 1
    assert claim(f) is None
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.outbox SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:t AND item_id='oldest'"
            ),
            {"t": f["tenants"][0]},
        )
    recovered = claim(f)
    assert recovered.item_id == "oldest" and recovered.lease_token != oldest.lease_token
    assert finish(f, recovered) == 1
    assert claim(f) is None
    due_now(f)
    assert claim(f).item_id == "future"


def test_actual_process_crash_and_expiry_recovery(projection):
    assert post(projection).status_code == 202
    child = multiprocessing.get_context("spawn").Process(
        target=child_process, args=(os.environ["TEST_WORKER_URL"], projection["tenants"][0], True)
    )
    with started_processes([child]):
        child.join(20)
        assert not child.is_alive(), f"Crash process {child.pid} did not finish"
        assert child.exitcode == 23
    before = rows(projection, "outbox")[0]
    assert before["state"] == "processing" and before["attempts"] == 1
    with projection["admin"].connect() as connection:
        connection.execute(text("SELECT pg_sleep(1.1)"))
    recovered = claim(projection, "survivor")
    assert recovered is not None and recovered.attempts == 2
    assert recovered.lease_token != before["lease_token"]
    assert finish(projection, recovered) == 1
    assert rows(projection, "outbox")[0]["state"] == "completed"


def test_stale_lease_cannot_complete_retry_or_renew(projection):
    assert post(projection).status_code == 202
    old = claim(projection)
    snapshot = read_snapshot(projection["worker"], old)
    assert renew_claim(projection["worker"], old)
    with projection["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.outbox SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": old.tenant_id},
        )
    newer = claim(projection, "worker-b")
    assert newer.lease_token != old.lease_token
    with pytest.raises(LeaseLost):
        complete_work(projection["worker"], old, snapshot)
    assert not retry_work(projection["worker"], old, "STALE_WORKER")
    assert not renew_claim(projection["worker"], old)
    assert finish(projection, newer) == 1


def test_idempotent_duplicate_attempt_and_redelivery(projection):
    assert post(projection).status_code == 202
    work = claim(projection)
    snapshot = read_snapshot(projection["worker"], work)
    assert complete_work(projection["worker"], work, snapshot) == 1
    with pytest.raises(LeaseLost):
        complete_work(projection["worker"], work, snapshot)
    # Simulate redelivery without changing canonical truth or prior materialization.
    with projection["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.outbox SET state='pending',completed_at=NULL,"
                "projected_revision=NULL,projected_head_revision=NULL WHERE tenant_id=:tenant"
            ),
            {"tenant": work.tenant_id},
        )
    retry = claim(projection)
    assert finish(projection, retry) == 1
    assert len(rows(projection, "item_materialization")) == 1
    assert rows(projection, "canonical_item")[0]["projection_revision"] == 1


def test_out_of_order_notifications_coalesce_to_current_truth(projection):
    receipt = post(projection).json()
    old = claim(projection, "old-notification")
    second_id = revision_two(projection)
    newer = claim(projection, "new-notification")
    assert newer.work_id == second_id and newer.target_head_revision == 2
    assert finish(projection, newer) == 1
    assert finish(projection, old) == 1  # Old notification reads latest canonical truth.
    row = rows(projection, "item_materialization")[0]
    assert row["source_head_revision"] == 2
    assert row["document"]["metadata"]["title"] == "New title"
    assert all(row["state"] == "completed" for row in rows(projection, "outbox"))
    progress = (
        projection["client"]
        .get(
            receipt["progress_url"], headers={"Authorization": f"Bearer {projection['tokens'][0]}"}
        )
        .json()
    )
    assert progress["projection"]["status"] == "superseded"


def test_stale_assembly_cannot_overwrite_newer_materialization(projection):
    assert post(projection).status_code == 202
    old = claim(projection, "old")
    stale = read_snapshot(projection["worker"], old)
    revision_two(projection)
    newer = claim(projection, "new")
    assert finish(projection, newer) == 1
    with pytest.raises(ProjectionFailure, match="DEPENDENCIES_CHANGED"):
        complete_work(projection["worker"], old, stale)
    assert rows(projection, "item_materialization")[0]["source_head_revision"] == 2
    assert retry_work(projection["worker"], old, "DEPENDENCIES_CHANGED")
    due_now(projection)
    assert finish(projection, claim(projection)) == 1


def test_projection_revision_increases_only_for_new_canonical_revision(projection):
    assert post(projection).status_code == 202
    assert finish(projection, claim(projection)) == 1
    revision_two(projection)
    assert finish(projection, claim(projection)) == 2
    row = rows(projection, "item_materialization")[0]
    assert row["projection_revision"] == row["source_head_revision"] == 2
    assert rows(projection, "canonical_item")[0]["projection_revision"] == 2


@pytest.mark.parametrize("stage", ["materialized", "before_commit"])
def test_atomic_materialization_and_completion_rollback(projection, stage):
    assert post(projection).status_code == 202
    work = claim(projection)

    def fail(current):
        if current == stage:
            raise RuntimeError("injected processing failure")

    with pytest.raises(RuntimeError):
        complete_work(
            projection["worker"], work, read_snapshot(projection["worker"], work), checkpoint=fail
        )
    assert rows(projection, "item_materialization") == []
    assert rows(projection, "canonical_item")[0]["projection_revision"] == 0
    assert rows(projection, "outbox")[0]["state"] == "processing"
    assert retry_work(projection["worker"], work, "PROJECTION_PROCESSING_FAILED")
    assert rows(projection, "outbox")[0]["last_error_code"] == "PROJECTION_PROCESSING_FAILED"
    assert claim(projection) is None
    due_now(projection)
    assert finish(projection, claim(projection)) == 1


def test_failure_loop_records_retry_and_recovers(projection):
    accepted = post(projection).json()
    work = claim(projection)
    with projection["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.canonical_item SET metadata='{}' WHERE tenant_id=:tenant"),
            {"tenant": work.tenant_id},
        )
    assert not process_claim(projection["worker"], work, projection["worker_settings"])
    row = rows(projection, "outbox")[0]
    assert row["state"] == "retry_wait" and row["attempts"] == 1
    assert row["last_error_code"] == "INVALID_CANONICAL_METADATA"
    assert row["last_error_at"] is not None and row["completed_at"] is None
    assert rows(projection, "item_materialization") == []
    receipt = (
        projection["client"]
        .get(
            accepted["progress_url"], headers={"Authorization": f"Bearer {projection['tokens'][0]}"}
        )
        .json()
    )
    assert receipt["acceptance"] == "accepted" and receipt["projection"]["status"] == "retry_wait"
    with projection["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.canonical_item SET metadata=CAST(:metadata AS jsonb) WHERE tenant_id=:tenant"
            ),
            {"tenant": work.tenant_id, "metadata": json.dumps(body()["payload"])},
        )
    due_now(projection)
    recovered = claim(projection)
    assert recovered.attempts == 2
    assert process_claim(projection["worker"], recovered, projection["worker_settings"])


def test_lease_expiry_during_materialization_rolls_back(projection):
    assert post(projection).status_code == 202
    work = claim(projection, lease=1)

    def expire(stage):
        if stage == "materialized":
            with projection["admin"].connect() as connection:
                connection.execute(text("SELECT pg_sleep(1.1)"))

    with pytest.raises(LeaseLost):
        complete_work(
            projection["worker"], work, read_snapshot(projection["worker"], work), checkpoint=expire
        )
    assert rows(projection, "item_materialization") == []
    assert rows(projection, "canonical_item")[0]["projection_revision"] == 0
    assert finish(projection, claim(projection, "survivor")) == 1


def test_worker_role_is_scoped_and_cannot_change_canonical_content(projection):
    assert post(projection).status_code == 202
    assert post(projection, token=projection["tokens"][1]).status_code == 202
    with projection["worker"].connect() as connection:
        role = connection.execute(
            text("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")
        ).one()
        assert role == (False, False)
        assert connection.execute(text("SELECT count(*) FROM platform.outbox")).scalar_one() == 0
    with worker_transaction(projection["worker"], projection["tenants"][0]) as connection:
        assert connection.execute(
            text("SELECT DISTINCT tenant_id FROM platform.outbox")
        ).scalars().all() == [projection["tenants"][0]]
        assert (
            connection.execute(
                text(
                    "UPDATE platform.outbox SET attempts=99 WHERE tenant_id=:other RETURNING work_id"
                ),
                {"other": projection["tenants"][1]},
            ).all()
            == []
        )
    with pytest.raises(DBAPIError):
        with worker_transaction(projection["worker"], projection["tenants"][0]) as connection:
            connection.execute(text("UPDATE platform.canonical_item SET metadata='{}'"))
    with pytest.raises(DBAPIError):
        with projection["runtime"].begin() as connection:
            connection.execute(text("UPDATE platform.outbox SET attempts=99"))
    with pytest.raises(DBAPIError):
        with projection["runtime"].begin() as connection:
            connection.execute(text("SET ROLE search_worker"))
    assert finish(projection, claim(projection)) == 1
    with worker_transaction(projection["worker"], projection["tenants"][1]) as connection:
        assert connection.execute(text("SELECT * FROM platform.item_materialization")).all() == []


def test_placement_epoch_change_blocks_publication(projection):
    assert post(projection).status_code == 202
    work = claim(projection)
    snapshot = read_snapshot(projection["worker"], work)
    with projection["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.tenant SET placement_epoch=2 WHERE tenant_id=:tenant"),
            {"tenant": work.tenant_id},
        )
    with pytest.raises(ProjectionFailure, match="DEPENDENCIES_CHANGED"):
        complete_work(projection["worker"], work, snapshot)
    assert rows(projection, "item_materialization") == []


def test_real_commit_failure_records_retry_without_partial_materialization(projection):
    assert post(projection).status_code == 202
    work = claim(projection)
    function = "reject_projection_commit_" + uuid4().hex
    tenant = projection["tenants"][0]
    with projection["admin"].begin() as connection:
        connection.exec_driver_sql(f"""CREATE FUNCTION platform.{function}() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
                IF NEW.tenant_id = '{tenant}' THEN
                    RAISE EXCEPTION 'injected projection commit failure' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END $$""")
        for partition in range(4):
            connection.exec_driver_sql(f"""CREATE CONSTRAINT TRIGGER {function}
                AFTER INSERT ON platform.item_materialization_b{partition} DEFERRABLE INITIALLY DEFERRED
                FOR EACH ROW EXECUTE FUNCTION platform.{function}()""")
    try:
        assert not process_claim(projection["worker"], work, projection["worker_settings"])
        assert rows(projection, "item_materialization") == []
        assert rows(projection, "canonical_item")[0]["projection_revision"] == 0
        outbox = rows(projection, "outbox")[0]
        assert outbox["state"] == "retry_wait" and outbox["completed_at"] is None
        assert outbox["last_error_code"] == "PROJECTION_PROCESSING_FAILED"
    finally:
        with projection["admin"].begin() as connection:
            for partition in range(4):
                connection.exec_driver_sql(
                    f"DROP TRIGGER {function} ON platform.item_materialization_b{partition}"
                )
            connection.exec_driver_sql(f"DROP FUNCTION platform.{function}()")
    due_now(projection)
    assert finish(projection, claim(projection)) == 1


def test_accepted_work_survives_source_revocation(projection):
    assert post(projection).status_code == 202
    with projection["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.source_registration SET active=false WHERE tenant_id=:tenant"),
            {"tenant": projection["tenants"][0]},
        )
    assert finish(projection, claim(projection)) == 1
    assert rows(projection, "outbox")[0]["state"] == "completed"


def test_projection_status_history_is_atomic_and_immutable(projection):
    assert post(projection).status_code == 202
    work = claim(projection)
    assert retry_work(projection["worker"], work, "TRANSIENT_FAILURE")
    due_now(projection)
    recovered = claim(projection, "worker-b")
    assert finish(projection, recovered) == 1
    with worker_transaction(projection["worker"], work.tenant_id) as connection:
        history = connection.execute(
            text(
                "SELECT state,attempt,actor FROM platform.projection_transition ORDER BY happened_at"
            )
        ).all()
        assert history == [
            ("processing", 1, "worker-a"),
            ("retry_wait", 1, "worker-a"),
            ("processing", 2, "worker-b"),
            ("completed", 2, "worker-b"),
        ]
    with pytest.raises(DBAPIError):
        with worker_transaction(projection["worker"], work.tenant_id) as connection:
            connection.execute(text("DELETE FROM platform.projection_transition"))
