"""Retained-generation Kafka deferral must preserve exact supported rollback work."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_generation_rollback import finish_rollback, request_rollback, retained_target
from test_indexing import indexing as indexing
from test_kafka_integration import events
from test_mutation_lifecycle import mutation
from test_plan_generation_catchup import mutate_and_project
from test_projection import projection as projection

from search_platform.events.lifecycle import resume_deferred
from search_platform.events.schema import CatalogEvent
from search_platform.events.store import delivery_result, health
from search_platform.events.worker import process_event


def queued(f):
    target, created, source = retained_target(f)
    tenant = f["tenants"][0]
    mutate_and_project(
        f,
        mutation(
            "replace",
            created,
            event="late-generation-work",
            payload={"title": "Late canonical change"},
        ),
    )
    # A generation switch can strand work enqueued just before it. Inject that
    # exact persisted snapshot using existing canonical/source/epoch evidence.
    with f["admin"].begin() as c:
        c.execute(
            text("""INSERT INTO platform.index_work
          (placement_bucket,tenant_id,generation_id,item_id,projection_revision,
           generation_epoch,incarnation,canonical_revision,materialization,materialization_hash)
          SELECT w.placement_bucket,w.tenant_id,g.generation_id,w.item_id,w.projection_revision,
            g.epoch,w.incarnation,w.canonical_revision,w.materialization,w.materialization_hash
          FROM platform.index_work w JOIN platform.search_generation g
            ON g.tenant_id=w.tenant_id AND g.generation_id=:target
          WHERE w.tenant_id=:t AND w.generation_id=:source AND w.item_id='same-item'
          ORDER BY w.projection_revision DESC LIMIT 1 ON CONFLICT DO NOTHING"""),
            {"t": tenant, "source": source, "target": target["generation_id"]},
        )
    event = max(
        (
            e
            for e in events(f)
            if e["origin"] == "index" and e["intent"]["generation_id"] == target["generation_id"]
        ),
        key=lambda e: e["intent"]["projection_revision"],
    )
    return target, event


def test_late_retained_event_defers_and_supported_rollback_replays_same_identity(indexing):
    f = indexing
    target, row = queued(f)
    event = CatalogEvent.from_row(row)
    before = f["adapter"].get(UUID(target["generation_id"]), event.tenant_id, event.entity_id)
    assert process_event(f["worker"], f["adapter"], f["settings"], event, "late")
    deferred = next(e for e in events(f) if e["event_id"] == event.event_id)
    assert deferred["handling_outcome"] == "deferred_generation"
    assert deferred["searchable_at"] is None
    assert (
        f["adapter"].get(UUID(target["generation_id"]), event.tenant_id, event.entity_id) == before
    )
    assert resume_deferred(f["worker"], event.tenant_id) == 0
    assert health(f["worker"], event.tenant_id)["deferred_generation_work"] == 1
    response, rollback_id = request_rollback(f, target["generation_id"])
    assert response.status_code == 202, response.text
    assert resume_deferred(f["worker"], event.tenant_id) == 1
    replay = next(e for e in events(f) if e["event_id"] == event.event_id)
    assert replay["handled_at"] is replay["delivered_at"] is None
    assert replay["handling_outcome"] == "pending"
    assert CatalogEvent.from_row(replay) == event
    assert process_event(f["worker"], f["adapter"], f["settings"], event, "rollback-kafka")
    completed = next(e for e in events(f) if e["event_id"] == event.event_id)
    assert completed["handling_outcome"] == "completed"
    result = finish_rollback(f, rollback_id, converge=lambda _: None)
    assert result["status"] == "rolled_back"


def test_deferral_survives_delivery_ack_race_and_expired_producer_lease(indexing):
    f = indexing
    target, row = queued(f)
    event = CatalogEvent.from_row(row)
    token = uuid4()
    with f["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.kafka_event SET lease_token=:lease,
          lease_until=clock_timestamp()+interval '30 seconds' WHERE tenant_id=:t AND event_id=:e"""),
            {"t": event.tenant_id, "e": event.event_id, "lease": token},
        )
    claimed = {**row, "lease_token": token}
    assert process_event(f["worker"], f["adapter"], f["settings"], event, "ack-race")
    delivery_result(f["worker"], claimed, 0, 99)
    assert (
        next(e for e in events(f) if e["event_id"] == event.event_id)["handling_outcome"]
        == "deferred_generation"
    )
    # Crash before the SQL delivery acknowledgement, while the consumer already
    # persisted deferral. A live producer lease cannot be stolen by the wakeup.
    with f["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.kafka_event SET lease_token=:lease,delivered_at=NULL,
          partition_id=NULL,offset_id=NULL,lease_until=clock_timestamp()+interval '30 seconds'
          WHERE tenant_id=:t AND event_id=:e"""),
            {"t": event.tenant_id, "e": event.event_id, "lease": token},
        )
    response, _ = request_rollback(f, target["generation_id"])
    assert response.status_code == 202
    assert resume_deferred(f["worker"], event.tenant_id) == 0
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.kafka_event SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:t AND event_id=:e"
            ),
            {"t": event.tenant_id, "e": event.event_id},
        )
    assert resume_deferred(f["worker"], event.tenant_id) == 1
    delivery_result(f["worker"], claimed, 0, 100)
    assert next(e for e in events(f) if e["event_id"] == event.event_id)["delivered_at"] is None
    with pytest.raises(ValueError, match="AUTHORITY"):
        process_event(
            f["worker"],
            f["adapter"],
            f["settings"],
            event.model_copy(update={"tenant_id": f["tenants"][1]}),
            "foreign",
        )


def test_retained_work_with_a_live_indexer_lease_cannot_be_deferred(indexing):
    f = indexing
    _, row = queued(f)
    event = CatalogEvent.from_row(row)
    token = uuid4()
    with f["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.index_work SET state='processing',worker_id='in-flight',
          lease_token=:lease,lease_until=clock_timestamp()+interval '30 seconds'
          WHERE tenant_id=:t AND generation_id=:g AND item_id=:item AND projection_revision=:revision"""),
            {
                "t": event.tenant_id,
                "g": event.intent["generation_id"],
                "item": event.entity_id,
                "revision": event.intent["projection_revision"],
                "lease": token,
            },
        )
    assert process_event(f["worker"], f["adapter"], f["settings"], event, "racing") is False
    assert next(e for e in events(f) if e["event_id"] == event.event_id)["handled_at"] is None
    with f["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.index_work SET lease_until=clock_timestamp()-interval '1 second'
          WHERE tenant_id=:t AND generation_id=:g AND item_id=:item AND projection_revision=:revision"""),
            {
                "t": event.tenant_id,
                "g": event.intent["generation_id"],
                "item": event.entity_id,
                "revision": event.intent["projection_revision"],
            },
        )
    assert process_event(f["worker"], f["adapter"], f["settings"], event, "expired")
    assert (
        next(e for e in events(f) if e["event_id"] == event.event_id)["handling_outcome"]
        == "deferred_generation"
    )


def test_unfinished_history_with_unknown_mutation_age_is_never_healthy(projection):
    from test_acceptance import body, post

    f = projection
    assert post(f, body()).status_code == 202
    with f["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.kafka_event SET timing_origin='historical_or_unlinked'
          WHERE tenant_id=:t"""),
            {"t": f["tenants"][0]},
        )
    report = health(f["worker"], f["tenants"][0])
    assert report["unknown_origin_unfinished"] == 1
    assert report["unknown_original_mutation_age"] is True
    assert report["status"] == "degraded"
    assert report["freshness_samples"] == 0
