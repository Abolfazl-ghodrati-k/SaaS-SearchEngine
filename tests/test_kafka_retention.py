"""Completed transport compaction keeps source identity and unfinished obligations."""

import importlib.util
import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_kafka_generation_deferral import queued
from test_kafka_integration import events
from test_kafka_integration import historical_transport_database as historical_transport_database
from test_profile_search import populated
from test_projection import projection as projection
from test_rich_catalog import send

from search_platform.events.schema import CatalogEvent
from search_platform.events.store import delivery_result, health, prune_completed
from search_platform.events.worker import process_event
from search_platform.projection.store import worker_transaction

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


@contextmanager
def legacy_capture(f):
    # Simulate rows captured before0081: original atomic outbox/Kafka capture
    # stays enabled. Only the newly added source-seed trigger is absent here.
    with f["admin"].begin() as c:
        c.execute(text("ALTER TABLE platform.kafka_event DISABLE TRIGGER kafka_seed_origin"))
    try:
        yield
    finally:
        with f["admin"].begin() as c:
            c.execute(text("ALTER TABLE platform.kafka_event ENABLE TRIGGER kafka_seed_origin"))


def old_event(f, event_id, *, visible=False):
    with f["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.kafka_event SET mutation_at=clock_timestamp()-interval '9 days',
            created_at=clock_timestamp()-interval '9 days',handled_at=clock_timestamp()-interval '9 days',
            next_attempt_at=clock_timestamp()-interval '9 days',delivered_at=clock_timestamp()-interval '9 days',
            partition_id=0,offset_id=10,lease_token=NULL,lease_until=NULL,
            searchable_at=CASE WHEN :visible THEN clock_timestamp()-interval '9 days' ELSE NULL END
            WHERE tenant_id=:t AND event_id=:e"""),
            {"t": f["tenants"][0], "e": event_id, "visible": visible},
        )
    return next(r for r in events(f) if r["event_id"] == event_id)


def collect(f, limit=100, bounds=None, tenant=None):
    return prune_completed(
        f["worker"],
        tenant or f["tenants"][0],
        datetime.now(UTC) - timedelta(days=8),
        limit,
        bounds
        if bounds is not None
        else [{"partition_id": 0, "low_offset": 11, "committed_offset": 11}],
    )


@pytest.mark.parametrize("origin", ["projection", "fanout"])
def test_legacy_collection_restores_same_envelope_and_fences_late_acknowledgement(
    projection, origin
):
    f = projection
    tenant = f["tenants"][0]
    with legacy_capture(f):
        response = post(f, body()) if origin == "projection" else send(f)
        assert response.status_code == 202, response.text
    row = next(e for e in events(f) if e["origin"] == origin)
    assert process_event(f["worker"], Mock(), f["settings"], CatalogEvent.from_row(row), "original")
    before = old_event(f, row["event_id"])
    envelope = CatalogEvent.from_row(before)
    assert collect(f, bounds=[{"partition_id": 0, "low_offset": 10, "committed_offset": 11}]) == 0
    assert collect(f, bounds=[{"partition_id": 0, "low_offset": 11, "committed_offset": 10}]) == 0
    token = uuid4()
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.kafka_event SET lease_token=:token,lease_until=clock_timestamp()+interval '30 seconds' WHERE tenant_id=:t"
            ),
            {"t": tenant, "token": token},
        )
    assert collect(f) == 0
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.kafka_event SET lease_until=clock_timestamp()-interval '9 days' WHERE tenant_id=:t"
            ),
            {"t": tenant},
        )
    assert collect(f) == 1 and events(f) == []
    table = "outbox" if origin == "projection" else "catalog_fanout"
    with f["admin"].begin() as c:
        seed = c.execute(
            text(f"SELECT kafka_replay_seed FROM platform.{table} WHERE tenant_id=:t"),
            {"t": tenant},
        ).scalar_one()
        assert seed[0] == 1 and seed[1] == str(envelope.event_id)
        c.execute(
            text(
                f"UPDATE platform.{table} SET state='pending'"
                + (
                    ",completed_at=NULL,projected_revision=NULL,projected_head_revision=NULL"
                    if origin == "projection"
                    else ""
                )
                + " WHERE tenant_id=:t"
            ),
            {"t": tenant},
        )
    restored = events(f)[0]
    assert CatalogEvent.from_row(restored) == envelope
    assert restored["timing_origin"] == before["timing_origin"]
    assert restored["handled_at"] is restored["delivered_at"] is None
    delivery_result(f["worker"], {**before, "lease_token": token}, 0, 99)
    assert events(f)[0]["delivered_at"] is None
    assert process_event(f["worker"], Mock(), f["settings"], envelope, "reopened")
    assert events(f)[0]["handled_at"] is not None
    assert health(f["worker"], tenant)["persistent_totals"]["retained_events_deleted"] == 1


def test_current_index_requires_visibility_before_collection_and_restores_same_identity(
    indexing,
):
    from search_platform.indexing import visibility

    f = indexing
    tenant = f["tenants"][0]
    with legacy_capture(f):
        populated(f)
    indexes = [e for e in events(f) if e["origin"] == "index"]
    assert indexes
    target = indexes[-1]
    event = CatalogEvent.from_row(target)
    assert process_event(f["worker"], f["adapter"], f["settings"], event, "completed-index")
    old = old_event(f, event.event_id)
    assert collect(f) == 0
    # Obtain actual engine visibility through the ordinary visibility worker.
    for _ in range(30):
        work = visibility.claim(f["worker"], tenant, "visibility", 30)
        if work is None:
            break
        visibility.process(f["worker"], f["adapter"], work)
    with f["admin"].connect() as c:
        proof = c.execute(
            text("""SELECT visible_at FROM platform.visibility_progress WHERE tenant_id=:t
            AND generation_id=:g AND item_id=:i AND incarnation=:inc AND projection_revision>=:rev"""),
            {
                "t": tenant,
                "g": event.intent["generation_id"],
                "i": event.entity_id,
                "inc": event.incarnation,
                "rev": event.intent["projection_revision"],
            },
        ).scalar_one_or_none()
    assert proof is not None
    before = old_event(f, event.event_id, visible=True)
    event = CatalogEvent.from_row(before)
    assert collect(f) == 1
    with f["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.index_work SET state='pending',completed_at=NULL,next_attempt_at=clock_timestamp()
            WHERE tenant_id=:t AND generation_id=:g AND item_id=:i AND projection_revision=:rev"""),
            {
                "t": tenant,
                "g": event.intent["generation_id"],
                "i": event.entity_id,
                "rev": event.intent["projection_revision"],
            },
        )
    restored = next(e for e in events(f) if e["event_id"] == event.event_id)
    assert (
        CatalogEvent.from_row(restored) == event
        and restored["timing_origin"] == old["timing_origin"]
    )
    assert process_event(f["worker"], f["adapter"], f["settings"], event, "restored-index")


def test_source_lock_is_skipped_and_collection_limit_is_respected(projection):
    f = projection
    tenant = f["tenants"][0]
    with legacy_capture(f):
        for n in range(3):
            assert (
                post(
                    f, body(event_id=f"item-{n}", entity={"type": "item", "id": f"item-{n}"})
                ).status_code
                == 202
            )
    for row in events(f):
        assert process_event(
            f["worker"], Mock(), f["settings"], CatalogEvent.from_row(row), "original"
        )
        old_event(f, row["event_id"])
    with f["admin"].begin() as c:
        c.execute(
            text("SELECT work_id FROM platform.outbox WHERE tenant_id=:t FOR UPDATE"), {"t": tenant}
        ).all()
        assert collect(f) == 0
    assert collect(f, 1) == 1 and len(events(f)) == 2
    assert collect(f, 2) == 2 and events(f) == []
    assert health(f["worker"], tenant)["persistent_totals"]["retained_events_deleted"] == 3


def test_pending_dead_letter_and_dormant_generation_work_remain_retained(indexing):
    f = indexing
    _, row = queued(f)
    event = CatalogEvent.from_row(row)
    assert process_event(f["worker"], f["adapter"], f["settings"], event, "defer")
    with f["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.kafka_event SET mutation_at=clock_timestamp()-interval '9 days',
            created_at=clock_timestamp()-interval '9 days',handled_at=CASE WHEN handling_outcome='deferred_generation'
            THEN clock_timestamp()-interval '9 days' END,next_attempt_at=clock_timestamp()-interval '9 days'
            WHERE tenant_id=:t"""),
            {"t": event.tenant_id},
        )
    before = {r["event_id"] for r in events(f)}
    assert collect(f) == 0 and {r["event_id"] for r in events(f)} == before


def test_seed_is_atomic_immutable_and_worker_retention_scope_is_not_forgeable(projection):
    f = projection
    tenant = f["tenants"][0]
    assert post(f, body()).status_code == 202
    row = events(f)[0]
    with f["admin"].connect() as c:
        seed = c.execute(
            text("SELECT kafka_replay_seed FROM platform.outbox WHERE tenant_id=:t"), {"t": tenant}
        ).scalar_one()
    assert seed[1] == str(row["event_id"]) and seed[2] == row["source_id"]
    with pytest.raises(DBAPIError, match="KAFKA_REPLAY_SEED_IMMUTABLE"), f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.outbox SET kafka_replay_seed=jsonb_set(kafka_replay_seed,'{2}','\"forged\"') WHERE tenant_id=:t"
            ),
            {"t": tenant},
        )
    with (
        pytest.raises(DBAPIError, match="INVALID_KAFKA_RETENTION_SCOPE"),
        worker_transaction(f["worker"], tenant) as c,
    ):
        c.execute(
            text(
                "SELECT platform.prune_kafka_evidence(:foreign,clock_timestamp()-interval '8 days',1,'[]')"
            ),
            {"foreign": f["tenants"][1]},
        )
    with pytest.raises(DBAPIError), f["runtime"].begin() as c:
        c.execute(
            text(
                "SELECT platform.prune_kafka_evidence(:tenant,clock_timestamp()-interval '8 days',1,'[]')"
            ),
            {"tenant": tenant},
        )
    assert collect(f) == 0 and len(events(f)) == 1


def test_downgrade_refuses_to_discard_source_replay_provenance(projection):
    f = projection
    with legacy_capture(f):
        assert post(f, body()).status_code == 202
    row = events(f)[0]
    assert process_event(f["worker"], Mock(), f["settings"], CatalogEvent.from_row(row), "original")
    old_event(f, row["event_id"])
    assert collect(f) == 1
    path = Path("/app/migrations/versions/0081_transport_history_retention.py")
    spec = importlib.util.spec_from_file_location("retention_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with (
        pytest.raises(DBAPIError, match="KAFKA_REPLAY_SEEDS_REQUIRE_RETENTION"),
        f["admin"].begin() as c,
    ):
        with Operations.context(MigrationContext.configure(c)):
            module.downgrade()


def test_worker_cannot_forge_a_legacy_seed(projection):
    f = projection
    with legacy_capture(f):
        assert post(f, body()).status_code == 202
    with (
        pytest.raises(DBAPIError, match="KAFKA_REPLAY_SEED_OWNER_REQUIRED|permission denied"),
        worker_transaction(f["worker"], f["tenants"][0]) as c,
    ):
        c.execute(
            text(
                """UPDATE platform.outbox SET kafka_replay_seed=jsonb_build_array(1,CAST(:event AS text),source_id,target_head_revision,incarnation,created_at,work_id,'durable_intent_creation_before_commit',created_at) WHERE tenant_id=:t"""
            ),
            {"event": str(uuid4()), "t": f["tenants"][0]},
        )


def test_index_reopen_keeps_original_causal_scope_after_parent_was_collected(indexing):
    from search_platform.indexing import visibility

    f = indexing
    tenant = f["tenants"][0]
    with legacy_capture(f):
        target = populated(f)
        assert post(f, body()).status_code == 202
        parent = next(
            r for r in events(f) if r["origin"] == "projection" and r["entity_id"] == "same-item"
        )
        assert process_event(
            f["worker"], f["adapter"], f["settings"], CatalogEvent.from_row(parent), "parent"
        )
    child = next(
        r
        for r in events(f)
        if r["origin"] == "index"
        and r["entity_id"] == "same-item"
        and r["intent"]["generation_id"] == target["generation_id"]
    )
    assert (
        child["timing_origin"] == parent["timing_origin"] == "durable_intent_creation_before_commit"
    )
    assert process_event(
        f["worker"], f["adapter"], f["settings"], CatalogEvent.from_row(child), "child"
    )
    # Writes are deliberately unrefreshed. Establish real search visibility
    # through the same explicit refresh used by existing visibility fixtures.
    f["adapter"].refresh(target["physical_index"])
    for _ in range(30):
        work = visibility.claim(f["worker"], tenant, "visibility")
        if work is None:
            break
        assert visibility.process(f["worker"], f["adapter"], work)
    assert (
        next(r for r in events(f) if r["event_id"] == child["event_id"])["searchable_at"]
        is not None
    )
    old_event(f, parent["event_id"])
    before = old_event(f, child["event_id"], visible=True)
    assert collect(f, 1) == 1
    assert not any(r["event_id"] == parent["event_id"] for r in events(f))
    assert collect(f) == 1
    with f["admin"].begin() as c:
        c.execute(
            text(
                """UPDATE platform.index_work SET state='pending',completed_at=NULL,next_attempt_at=clock_timestamp() WHERE tenant_id=:t AND generation_id=:g AND item_id='same-item' AND projection_revision=:rev"""
            ),
            {
                "t": tenant,
                "g": target["generation_id"],
                "rev": child["intent"]["projection_revision"],
            },
        )
    restored = next(r for r in events(f) if r["event_id"] == child["event_id"])
    assert CatalogEvent.from_row(restored) == CatalogEvent.from_row(before)
    assert restored["timing_origin"] == "durable_intent_creation_before_commit"
    assert process_event(
        f["worker"], f["adapter"], f["settings"], CatalogEvent.from_row(restored), "reopened"
    )


@pytest.mark.parametrize("status", ["failed", "replay_pending", "unhandled"])
def test_old_completed_source_does_not_allow_unresolved_transport_collection(projection, status):
    f = projection
    with legacy_capture(f):
        assert post(f, body()).status_code == 202
    row = events(f)[0]
    assert process_event(f["worker"], Mock(), f["settings"], CatalogEvent.from_row(row), "original")
    old_event(f, row["event_id"])
    field = {
        "failed": "failed_at=clock_timestamp()-interval '9 days',last_error='INDEXING_FAILED'",
        "replay_pending": "handled_at=NULL,failed_at=clock_timestamp()-interval '9 days'",
        "unhandled": "handled_at=NULL",
    }[status]
    with f["admin"].begin() as c:
        c.execute(
            text(f"UPDATE platform.kafka_event SET {field} WHERE tenant_id=:t"),
            {"t": f["tenants"][0]},
        )
        if status == "replay_pending":
            c.execute(
                text("UPDATE platform.kafka_event SET failed_at=NULL WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            )
    if status == "replay_pending":
        assert events(f)[0]["replay_pending"]
    assert collect(f) == 0 and len(events(f)) == 1


def test_worker_cannot_insert_forged_fanout_provenance(projection):
    f = projection
    assert send(f).status_code == 202
    with (
        pytest.raises(DBAPIError, match="KAFKA_REPLAY_SEED_MUST_BE_CAPTURED"),
        worker_transaction(f["worker"], f["tenants"][0]) as c,
    ):
        c.execute(
            text(
                """INSERT INTO platform.catalog_fanout(tenant_id,source_id,work_id,root_work,entity_type,entity_id,kafka_replay_seed) SELECT tenant_id,source_id,CAST(:w AS uuid),CAST(:w AS uuid),entity_type,entity_id,kafka_replay_seed FROM platform.catalog_fanout WHERE tenant_id=:t LIMIT 1"""
            ),
            {"w": str(uuid4()), "t": f["tenants"][0]},
        )


def test_empty_migration_round_trip_preserves_prior_prune_function(historical_transport_database):
    from alembic import command

    config, f = historical_transport_database
    command.upgrade(config, "0080")
    signature = "platform.prune_kafka_evidence(text,timestamptz,integer,jsonb)"
    with f["admin"].connect() as c:
        before = c.execute(
            text("SELECT pg_get_functiondef(to_regprocedure(:signature))"), {"signature": signature}
        ).scalar_one()
        assert before
    # Downgrade keeps the newer mutation timestamp as an additional age floor.
    expected = before.replace(
        "GREATEST(e.created_at,e.delivered_at,e.handled_at,",
        "GREATEST(e.created_at,e.mutation_at,e.delivered_at,e.handled_at,",
    )
    assert expected != before
    command.upgrade(config, "0081")
    command.downgrade(config, "0080")
    with f["admin"].connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0080"
        assert (
            c.execute(
                text("SELECT pg_get_functiondef(to_regprocedure(:signature))"),
                {"signature": signature},
            ).scalar_one()
            == expected
        )
    command.upgrade(config, "0081")
    with f["admin"].connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0081"
        assert (
            c.execute(
                text("SELECT pg_get_functiondef(to_regprocedure(:signature))"),
                {"signature": signature},
            ).scalar_one()
            != expected
        )


def test_redundant_seed_can_downgrade_while_original_transport_provenance_remains(
    historical_transport_database,
):
    from alembic import command

    from search_platform.canonical_acceptance.service import accept_item
    from search_platform.configuration.settings import Settings
    from search_platform.contracts.acceptance import ItemCreate
    from search_platform.infrastructure.local_provision import issue_token, provision
    from search_platform.tenancy.authentication import verify_bearer

    config, f = historical_transport_database
    command.upgrade(config, "0081")
    tenant = "retained-transport"
    principal, version = provision(f["admin"], tenant, "source")
    f["tenants"] = [tenant]
    settings = Settings()
    bearer = issue_token(settings, tenant, "source", principal, version)
    claims = verify_bearer("Bearer " + bearer, settings)
    assert (
        accept_item(
            f["runtime"], claims, ItemCreate.model_validate(body()), "retention-roundtrip"
        ).status
        == "accepted"
    )
    before = CatalogEvent.from_row(events(f)[0])
    with f["admin"].connect() as c:
        assert c.execute(
            text("SELECT kafka_replay_seed IS NOT NULL FROM platform.outbox")
        ).scalar_one()
    command.downgrade(config, "0080")
    assert CatalogEvent.from_row(events(f)[0]) == before
    command.upgrade(config, "0081")
    assert CatalogEvent.from_row(events(f)[0]) == before
    command.upgrade(config, "head")
    assert CatalogEvent.from_row(events(f)[0]) == before
    assert process_event(f["worker"], Mock(), settings, before, "original")


def test_replay_seed_is_stable_across_session_time_zones(projection):
    import json

    f = projection
    tenant = f["tenants"][0]
    with legacy_capture(f):
        assert post(f, body()).status_code == 202
    row = events(f)[0]
    assert process_event(f["worker"], Mock(), f["settings"], CatalogEvent.from_row(row), "original")
    old = old_event(f, row["event_id"])
    with worker_transaction(f["worker"], tenant) as c:
        c.execute(text("SET LOCAL TIME ZONE 'Asia/Tehran'"))
        assert (
            c.execute(
                text("SELECT platform.prune_kafka_evidence(:t,:before,1,CAST(:bounds AS jsonb))"),
                {
                    "t": tenant,
                    "before": datetime.now(UTC) - timedelta(days=8),
                    "bounds": json.dumps(
                        [{"partition_id": 0, "low_offset": 11, "committed_offset": 11}]
                    ),
                },
            ).scalar_one()
            == 1
        )
    with f["admin"].begin() as c:
        c.execute(
            text(
                """UPDATE platform.outbox SET state='pending',completed_at=NULL,projected_revision=NULL,projected_head_revision=NULL WHERE tenant_id=:t"""
            ),
            {"t": tenant},
        )
    restored = events(f)[0]
    assert CatalogEvent.from_row(restored) == CatalogEvent.from_row(old)
    assert process_event(
        f["worker"], Mock(), f["settings"], CatalogEvent.from_row(restored), "restored"
    )
    # Reopening changed latest activity, so the retained event cannot disappear
    # merely because its original immutable capture timestamp remains old.
    assert collect(f) == 0


def test_old_unproved_visibility_does_not_starve_other_completed_history(indexing):
    f = indexing
    with legacy_capture(f):
        populated(f)
    target = next(e for e in reversed(events(f)) if e["origin"] == "index")
    assert process_event(
        f["worker"], f["adapter"], f["settings"], CatalogEvent.from_row(target), "index"
    )
    old_event(f, target["event_id"])
    with legacy_capture(f):
        assert post(f, body()).status_code == 202
    parent = next(
        e for e in events(f) if e["origin"] == "projection" and e["entity_id"] == "same-item"
    )
    assert process_event(
        f["worker"], f["adapter"], f["settings"], CatalogEvent.from_row(parent), "projection"
    )
    old_event(f, parent["event_id"])
    assert collect(f, 1) == 1
    remaining = {e["event_id"] for e in events(f)}
    assert target["event_id"] in remaining and parent["event_id"] not in remaining
