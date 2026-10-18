"""RLS-scoped transport progress, separate from canonical and projection progress."""

import json
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from search_platform.events.schema import CatalogEvent
from search_platform.projection.store import worker_transaction


def claim_delivery(engine: Engine, tenant: str) -> dict[str, Any] | None:
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
          SELECT event_id FROM platform.kafka_event WHERE tenant_id=:tenant
            AND delivered_at IS NULL AND handled_at IS NULL AND failed_at IS NULL
            AND next_attempt_at<=clock_timestamp()
            AND (lease_until IS NULL OR lease_until<=clock_timestamp())
          ORDER BY next_attempt_at,event_id FOR UPDATE SKIP LOCKED LIMIT 1)
          UPDATE platform.kafka_event e SET lease_token=:token,
            lease_until=clock_timestamp()+interval '30 seconds',delivery_attempts=delivery_attempts+1
          FROM candidate c WHERE e.tenant_id=:tenant AND e.event_id=c.event_id RETURNING e.*"""),
                {"tenant": tenant, "token": uuid4()},
            )
            .mappings()
            .one_or_none()
        )
        return dict(row) if row else None


def delivery_result(
    engine: Engine, row: dict[str, Any], partition: int | None, offset: int | None
) -> None:
    with worker_transaction(engine, row["tenant_id"]) as connection:
        connection.execute(
            text("""UPDATE platform.kafka_event SET
          delivered_at=CASE WHEN CAST(:partition AS integer) IS NOT NULL THEN clock_timestamp() ELSE NULL END,
          partition_id=:partition,offset_id=:offset,lease_token=NULL,lease_until=NULL,
          last_error=CASE WHEN CAST(:partition AS integer) IS NULL THEN 'KAFKA_DELIVERY_FAILED' ELSE NULL END,
          next_attempt_at=clock_timestamp()+interval '5 seconds'
          WHERE tenant_id=:tenant AND event_id=:event AND lease_token=:token"""),
            {
                "tenant": row["tenant_id"],
                "event": row["event_id"],
                "token": row["lease_token"],
                "partition": partition,
                "offset": offset,
            },
        )


class EventAuthorityMismatch(ValueError):
    """A broker envelope does not match immutable durable intent authority."""


def authoritative_event(engine: Engine, event: CatalogEvent) -> dict[str, Any]:
    with worker_transaction(engine, event.tenant_id) as connection:
        row = (
            connection.execute(
                text("""SELECT * FROM platform.kafka_event
          WHERE tenant_id=:tenant AND event_id=:event"""),
                {"tenant": event.tenant_id, "event": event.event_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None or CatalogEvent.from_row(row) != event:
            raise EventAuthorityMismatch("EVENT_AUTHORITY_MISMATCH")
        return dict(row)


def handled(engine: Engine, event: CatalogEvent, error: str | None = None) -> None:
    with worker_transaction(engine, event.tenant_id) as connection:
        connection.execute(
            text("""UPDATE platform.kafka_event SET
          handled_at=CASE WHEN CAST(:error AS text) IS NULL THEN clock_timestamp() ELSE NULL END,
          failed_at=CASE WHEN CAST(:error AS text) IS NULL THEN NULL ELSE clock_timestamp() END,last_error=:error
          WHERE tenant_id=:tenant AND event_id=:event"""),
            {"tenant": event.tenant_id, "event": event.event_id, "error": error},
        )


def intent_state(engine: Engine, event: CatalogEvent) -> str | None:
    # Identifiers below are fixed internal choices; event data remains bound.
    table = {"projection": "outbox", "fanout": "catalog_fanout", "index": "index_work"}[
        event.event_type
    ]
    predicate = (
        "work_id=:work"
        if event.event_type != "index"
        else ("generation_id=:generation AND item_id=:item AND projection_revision=:revision")
    )
    with worker_transaction(engine, event.tenant_id) as connection:
        return connection.execute(
            text(f"SELECT state FROM platform.{table} WHERE tenant_id=:tenant AND {predicate}"),
            {
                "tenant": event.tenant_id,
                "work": event.intent.get("work_id"),
                "generation": event.intent.get("generation_id"),
                "item": event.entity_id,
                "revision": event.intent.get("projection_revision"),
            },
        ).scalar_one_or_none()


def health(engine: Engine, tenant: str) -> dict[str, Any]:
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH measured AS (
          SELECT e.*, (e.origin='index' AND EXISTS(SELECT FROM platform.search_generation g
            WHERE g.tenant_id=e.tenant_id AND g.generation_id::text=e.intent->>'generation_id'
              AND g.state IN ('building','active'))
            AND EXISTS(SELECT FROM platform.index_work w
              WHERE w.placement_bucket=(e.intent->>'placement_bucket')::smallint
                AND w.tenant_id=e.tenant_id AND w.generation_id::text=e.intent->>'generation_id'
                AND w.item_id=e.entity_id AND w.projection_revision=(e.intent->>'projection_revision')::bigint
                AND w.state NOT IN ('superseded','cancelled'))
            AND EXISTS(SELECT FROM platform.canonical_item c
              WHERE c.placement_bucket=(e.intent->>'placement_bucket')::smallint
                AND c.tenant_id=e.tenant_id AND c.item_id=e.entity_id
                AND c.incarnation=e.incarnation)) AS requires_visibility,
          (e.handling_outcome='deferred_generation' AND EXISTS(
            SELECT FROM platform.search_generation g
            WHERE g.tenant_id=e.tenant_id AND g.generation_id::text=e.intent->>'generation_id'
              AND (g.state IN ('building','active') OR (g.state='retained' AND EXISTS(
                SELECT FROM platform.generation_rollback r WHERE r.tenant_id=g.tenant_id
                  AND r.target_generation_id=g.generation_id AND r.target_generation_version=g.version
                  AND r.target_generation_epoch=g.epoch AND r.status IN ('pending','rolling_back','retry_wait')))))) AS ready_deferred
          FROM platform.kafka_event e WHERE e.tenant_id=:tenant)
          SELECT count(*) FILTER(WHERE delivered_at IS NULL AND handled_at IS NULL AND failed_at IS NULL OR ready_deferred) AS delivery_backlog,
          count(*) FILTER(WHERE delivered_at IS NULL AND handled_at IS NOT NULL AND handling_outcome<>'deferred_generation') AS completed_without_transport,
          count(*) FILTER(WHERE origin='index' AND handled_at IS NOT NULL AND searchable_at IS NULL AND NOT requires_visibility AND handling_outcome<>'deferred_generation') AS resolved_without_visibility,
          count(*) FILTER(WHERE handling_outcome='deferred_generation') AS deferred_generation_work,
          count(*) FILTER(WHERE ready_deferred) AS ready_deferred_generation_work,
          count(*) FILTER(WHERE timing_origin='historical_or_unlinked' AND (handled_at IS NULL OR requires_visibility AND searchable_at IS NULL OR ready_deferred)) AS unknown_origin_unfinished,
          count(*) FILTER(WHERE handled_at IS NULL AND failed_at IS NULL OR ready_deferred) AS processing_backlog,
          count(*) FILTER(WHERE failed_at IS NOT NULL) AS dead_letters,
          count(*) FILTER(WHERE requires_visibility AND searchable_at IS NULL) AS visibility_backlog,
          COALESCE(EXTRACT(epoch FROM clock_timestamp()-min(mutation_at)
            FILTER(WHERE handled_at IS NULL OR requires_visibility AND searchable_at IS NULL OR ready_deferred)),0)::float8 AS oldest_unprocessed_seconds,
          percentile_cont(ARRAY[0.5,0.95,0.99]) WITHIN GROUP(ORDER BY GREATEST(0,EXTRACT(epoch FROM delivered_at-mutation_at)))
            FILTER(WHERE delivered_at IS NOT NULL AND timing_origin='durable_intent_creation_before_commit' AND mutation_at>=clock_timestamp()-interval '24 hours') AS mutation_to_kafka_seconds,
          percentile_cont(ARRAY[0.5,0.95,0.99]) WITHIN GROUP(ORDER BY GREATEST(0,EXTRACT(epoch FROM handled_at-delivered_at)))
            FILTER(WHERE handled_at IS NOT NULL AND delivered_at IS NOT NULL AND timing_origin='durable_intent_creation_before_commit' AND mutation_at>=clock_timestamp()-interval '24 hours') AS consumer_processing_seconds,
          percentile_cont(ARRAY[0.5,0.95,0.99]) WITHIN GROUP(ORDER BY GREATEST(0,EXTRACT(epoch FROM searchable_at-mutation_at)))
            FILTER(WHERE requires_visibility AND searchable_at IS NOT NULL AND timing_origin='durable_intent_creation_before_commit' AND mutation_at>=clock_timestamp()-interval '24 hours') AS mutation_to_searchable_seconds,
          count(*) FILTER(WHERE requires_visibility AND searchable_at IS NOT NULL AND timing_origin='durable_intent_creation_before_commit' AND mutation_at>=clock_timestamp()-interval '24 hours') AS freshness_samples,
          count(*) FILTER(WHERE requires_visibility AND searchable_at IS NOT NULL AND (timing_origin='historical_or_unlinked' OR mutation_at<clock_timestamp()-interval '24 hours')) AS historical_visibility_samples
          FROM measured"""),
                {"tenant": tenant},
            )
            .mappings()
            .one()
        )
        result = dict(row)
        totals = (
            connection.execute(
                text("SELECT * FROM platform.kafka_operational_totals WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            )
            .mappings()
            .one_or_none()
        )
        result["persistent_totals"] = (
            {k: v for k, v in totals.items() if k not in ("tenant_id", "updated_at")}
            if totals
            else {}
        )
        result["persistent_totals_scope"] = "since_0076_with_available_history_seed"
        result["replay_pending"] = connection.execute(
            text(
                "SELECT count(*) FROM platform.kafka_event WHERE tenant_id=:tenant AND replay_pending"
            ),
            {"tenant": tenant},
        ).scalar_one()
        freshness = result["mutation_to_searchable_seconds"]
        result["status"] = (
            "degraded"
            if (
                result["dead_letters"]
                or result["unknown_origin_unfinished"]
                or result["oldest_unprocessed_seconds"] > 180
                or freshness is not None
                and (freshness[1] > 120 or freshness[2] > 180)
            )
            else "warming"
            if not result["freshness_samples"]
            else "healthy"
        )
        # Intent timestamps precede commit, so this is a conservative latency
        # measurement, not PostgreSQL commit timestamp precision. Historical
        # backfill and an arbitrary workload cannot establish an SLO PASS.
        result["measurement_window_seconds"] = 86400
        result["timing_origin"] = "durable_intent_creation_before_commit"
        result["unknown_original_mutation_age"] = bool(result["unknown_origin_unfinished"])
        result["oldest_age_scope"] = (
            "recorded_intent_age; historical_or_unlinked_origin_can_be_unknown"
        )
        result["freshness_qualified"] = False
        return result


def attempted(engine: Engine, event: CatalogEvent) -> None:
    with worker_transaction(engine, event.tenant_id) as connection:
        connection.execute(
            text("""UPDATE platform.kafka_event SET processing_attempts=processing_attempts+1
          WHERE tenant_id=:tenant AND event_id=:event"""),
            {"tenant": event.tenant_id, "event": event.event_id},
        )


def replay(engine: Engine, tenant: str, event_id: UUID) -> dict[str, Any]:
    """Reschedule a retained dead letter after inspecting its authoritative work."""
    with worker_transaction(engine, tenant) as connection:
        identity = (
            connection.execute(
                text(
                    "SELECT * FROM platform.kafka_event WHERE tenant_id=:tenant AND event_id=:event"
                ),
                {"tenant": tenant, "event": event_id},
            )
            .mappings()
            .one()
        )
        origin = identity["origin"]
        table = {"projection": "outbox", "fanout": "catalog_fanout", "index": "index_work"}[origin]
        predicate = (
            "work_id=:work"
            if origin != "index"
            else "generation_id=:generation AND item_id=:item AND projection_revision=:revision"
        )
        parameters = {
            "tenant": tenant,
            "event": event_id,
            "work": identity["intent"].get("work_id"),
            "generation": identity["intent"].get("generation_id"),
            "item": identity["entity_id"],
            "revision": identity["intent"].get("projection_revision"),
        }
        # Workers lock source work before the capture trigger locks kafka_event.
        # NOWAIT also makes operator replay bounded during concurrent handling.
        work = (
            connection.execute(
                text(
                    f"SELECT state,lease_until,COALESCE(lease_until>clock_timestamp(),false) AS leased "
                    f"FROM platform.{table} WHERE tenant_id=:tenant AND {predicate} FOR UPDATE NOWAIT"
                ),
                parameters,
            )
            .mappings()
            .one_or_none()
        )
        row = (
            connection.execute(
                text("""SELECT *,COALESCE(lease_until>clock_timestamp(),false) AS leased
              FROM platform.kafka_event WHERE tenant_id=:tenant AND event_id=:event
              FOR UPDATE NOWAIT"""),
                parameters,
            )
            .mappings()
            .one()
        )
        if row["handled_at"] is not None:
            raise ValueError("Completed work requires reconciliation or rebuild")
        if row["failed_at"] is None:
            raise ValueError(
                "Replay requires a retained dead letter; pending work retries automatically"
            )
        if row["leased"] or work is not None and work["leased"]:
            raise ValueError("Active work or delivery lease must expire before replay")
        if work is None or work["state"] in ("completed", "superseded", "cancelled"):
            raise ValueError("Missing or terminal source work requires reconciliation or rebuild")
        if work["state"] == "quarantined":
            if origin != "index":
                raise ValueError("Unsupported quarantine requires source-specific recovery")
            connection.execute(
                text("""UPDATE platform.index_work SET state='retry_wait',
                  next_attempt_at=clock_timestamp(),last_error_code=NULL
                  WHERE tenant_id=:tenant AND generation_id=:generation AND item_id=:item
                    AND projection_revision=:revision AND state='quarantined'"""),
                parameters,
            )
        connection.execute(
            text("""UPDATE platform.kafka_event SET delivered_at=NULL,partition_id=NULL,
              offset_id=NULL,failed_at=NULL,last_error=NULL,processing_attempts=0,
              next_attempt_at=clock_timestamp(),lease_token=NULL,lease_until=NULL
              WHERE tenant_id=:tenant AND event_id=:event"""),
            parameters,
        )
        return {
            "tenant_id": tenant,
            "event_id": str(event_id),
            "status": "replay_scheduled",
            "recovery_qualified": False,
            "qualification": "await_handling_and_search_visibility",
        }


def prune_completed(
    engine: Engine, tenant: str, before: datetime, limit: int, watermarks: list[dict[str, int]]
) -> int:
    """Delete only obsolete transport evidence; retain source and replay authority."""
    if before.tzinfo is None or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("Retention requires an aware cutoff and a batch of 1..1000")
    if len(watermarks) > 64:
        raise ValueError("Retention supports at most 64 broker partitions per batch")
    seen = set()
    for row in watermarks:
        if (
            set(row) != {"partition_id", "low_offset", "committed_offset"}
            or any(type(value) is not int or value < 0 for value in row.values())
            or row["partition_id"] in seen
        ):
            raise ValueError("Invalid or duplicate broker retention watermark")
        seen.add(row["partition_id"])
    with worker_transaction(engine, tenant) as connection:
        return int(
            connection.execute(
                text(
                    "SELECT platform.prune_kafka_evidence(:tenant,:before,:limit,CAST(:bounds AS jsonb))"
                ),
                {
                    "tenant": tenant,
                    "before": before,
                    "limit": limit,
                    "bounds": json.dumps(watermarks),
                },
            ).scalar_one()
        )


def recover_expired_delivery(
    engine: Engine, tenant: str, low_watermarks: dict[int, int], limit: int = 100
) -> int:
    """Republish retained unfinished intents whose broker records have expired.

    Broker retention may be byte-based, not just time-based. Durable SQL evidence
    closes that transport gap without inventing a new canonical mutation. A
    concurrent consumer can produce a harmless duplicate, never a lost intent.
    """
    if type(limit) is not int or not 1 <= limit <= 100 or len(low_watermarks) > 64:
        raise ValueError("Invalid retention-gap recovery bound")
    if any(
        type(k) is not int or k < 0 or type(v) is not int or v < 0
        for k, v in low_watermarks.items()
    ):
        raise ValueError("Invalid broker low watermark")
    bounds = json.dumps([{"partition_id": k, "low_offset": v} for k, v in low_watermarks.items()])
    with worker_transaction(engine, tenant) as connection:
        return len(
            connection.execute(
                text("""WITH candidate AS (
          SELECT e.event_id FROM platform.kafka_event e
          WHERE e.tenant_id=:tenant AND e.delivered_at IS NOT NULL
            AND e.handled_at IS NULL AND e.failed_at IS NULL AND e.lease_token IS NULL
            AND EXISTS(SELECT FROM jsonb_to_recordset(CAST(:bounds AS jsonb)) AS b(partition_id integer,low_offset bigint)
              WHERE b.partition_id=e.partition_id AND b.low_offset>e.offset_id)
          ORDER BY e.mutation_at,e.event_id LIMIT :limit FOR UPDATE OF e SKIP LOCKED)
          UPDATE platform.kafka_event e SET delivered_at=NULL,partition_id=NULL,offset_id=NULL,
            next_attempt_at=clock_timestamp(),last_error='KAFKA_RETENTION_REPLAY'
          FROM candidate c WHERE e.tenant_id=:tenant AND e.event_id=c.event_id RETURNING e.event_id"""),
                {"tenant": tenant, "bounds": bounds, "limit": limit},
            )
            .scalars()
            .all()
        )


def recover_stalled_delivery(engine: Engine, tenant: str, limit: int = 100) -> int:
    """Republish unfinished SQL truth after a bounded transport-progress stall.

    A corrupt/quarantined broker copy must not strand the valid durable intent
    until seven-day broker retention. Identity, mutation age and retry evidence
    remain unchanged; concurrent consumers may safely observe duplicates.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Stalled transport recovery batch must be 1..100")
    with worker_transaction(engine, tenant) as connection:
        return len(
            connection.execute(
                text("""WITH candidate AS (
          SELECT e.event_id FROM platform.kafka_event e WHERE e.tenant_id=:tenant
            AND e.delivered_at<clock_timestamp()-interval '180 seconds'
            AND e.handled_at IS NULL AND e.failed_at IS NULL
            AND (e.lease_until IS NULL OR e.lease_until<=clock_timestamp())
          ORDER BY e.mutation_at,e.event_id LIMIT :limit FOR UPDATE OF e SKIP LOCKED)
          UPDATE platform.kafka_event e SET delivered_at=NULL,partition_id=NULL,offset_id=NULL,
            lease_token=NULL,lease_until=NULL,next_attempt_at=clock_timestamp(),
            last_error='KAFKA_STALLED_TRANSPORT_REPLAY'
          FROM candidate c WHERE e.tenant_id=:tenant AND e.event_id=c.event_id RETURNING e.event_id"""),
                {"tenant": tenant, "limit": limit},
            )
            .scalars()
            .all()
        )
