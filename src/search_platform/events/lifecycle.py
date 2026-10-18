"""Durable deferral and bounded reactivation of inactive-generation transport work."""

from sqlalchemy import Engine, text

from search_platform.events.schema import CatalogEvent
from search_platform.events.store import authoritative_event
from search_platform.indexing.store import lock_tenant
from search_platform.projection.store import worker_transaction

ELIGIBLE = """(g.state IN ('building','active') OR (g.state='retained' AND EXISTS
  (SELECT FROM platform.generation_rollback r WHERE r.tenant_id=g.tenant_id
    AND r.target_generation_id=g.generation_id AND r.target_generation_version=g.version
    AND r.target_generation_epoch=g.epoch AND r.status IN ('pending','rolling_back','retry_wait'))))"""


def defer_inactive(engine: Engine, event: CatalogEvent) -> bool:
    """Persist a transport outcome, preserving original pending work for rollback."""
    if event.event_type != "index":
        return False
    authoritative_event(engine, event)
    with worker_transaction(engine, event.tenant_id) as connection:
        lock_tenant(connection, event.tenant_id)
        work = (
            connection.execute(
                text(
                    """SELECT w.* FROM platform.index_work w JOIN platform.search_generation g
              USING(placement_bucket,tenant_id,generation_id)
              WHERE w.tenant_id=:tenant AND w.placement_bucket=:bucket
                AND w.generation_id=:generation AND w.item_id=:item AND w.projection_revision=:revision
                AND w.generation_epoch=g.epoch AND g.state='retained' AND NOT """
                    + ELIGIBLE
                    + """
                AND w.state IN ('pending','retry_wait','processing')
                AND (w.lease_until IS NULL OR w.lease_until<=clock_timestamp())
              FOR UPDATE OF w"""
                ),
                {
                    "tenant": event.tenant_id,
                    "bucket": event.intent["placement_bucket"],
                    "generation": event.intent["generation_id"],
                    "item": event.entity_id,
                    "revision": event.intent["projection_revision"],
                },
            )
            .mappings()
            .one_or_none()
        )
        if work is None:
            return False
        return (
            connection.execute(
                text("""UPDATE platform.kafka_event SET handled_at=clock_timestamp(),
              handling_outcome='deferred_generation'
              WHERE tenant_id=:tenant AND event_id=:event AND origin='index'
                AND handled_at IS NULL AND failed_at IS NULL RETURNING 1"""),
                {"tenant": event.tenant_id, "event": event.event_id},
            ).scalar_one_or_none()
            is not None
        )


def resume_deferred(engine: Engine, tenant: str, limit: int = 16) -> int:
    """Wake the same retained identities only when original fenced work is executable."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Generation wakeup batch must be 1..100")
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        return len(
            connection.execute(
                text(
                    """WITH eligible AS MATERIALIZED (
              SELECT g.* FROM platform.search_generation g WHERE g.tenant_id=:tenant AND """
                    + ELIGIBLE
                    + """
              ), candidate AS (
              SELECT e.event_id FROM eligible g JOIN platform.kafka_event e
                ON e.tenant_id=g.tenant_id AND (e.intent->>'generation_id')::uuid=g.generation_id
                  AND e.origin='index' AND e.handling_outcome='deferred_generation'
              JOIN platform.index_work w ON w.tenant_id=e.tenant_id
                AND w.placement_bucket=(e.intent->>'placement_bucket')::smallint
                AND w.generation_id=(e.intent->>'generation_id')::uuid
                AND w.item_id=e.entity_id AND w.projection_revision=(e.intent->>'projection_revision')::bigint
              WHERE e.tenant_id=:tenant
                AND e.failed_at IS NULL AND (e.lease_until IS NULL OR e.lease_until<=clock_timestamp())
                AND w.generation_epoch=g.epoch
                AND w.state IN ('pending','retry_wait','processing')
                AND (w.lease_until IS NULL OR w.lease_until<=clock_timestamp())
              ORDER BY e.mutation_at,e.event_id LIMIT :limit FOR UPDATE OF w,e SKIP LOCKED)
              UPDATE platform.kafka_event e SET delivered_at=NULL,partition_id=NULL,offset_id=NULL,
                handled_at=NULL,searchable_at=NULL,last_error=NULL,next_attempt_at=clock_timestamp(),
                handling_outcome='pending',lease_token=NULL,lease_until=NULL
              FROM candidate c WHERE e.tenant_id=:tenant AND e.event_id=c.event_id RETURNING e.event_id"""
                ),
                {"tenant": tenant, "limit": limit},
            )
            .scalars()
            .all()
        )
