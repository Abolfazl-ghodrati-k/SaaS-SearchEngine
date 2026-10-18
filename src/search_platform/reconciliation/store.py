"""Durable bounded reconciliation discovery, claims, evaluation, and repair enqueueing."""

import hashlib
import json
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import Engine, text

from search_platform.indexing.document import canonical_json, convert
from search_platform.indexing.store import enqueue, lock_tenant
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import worker_transaction


def stable_id(
    tenant: str, item: str, incarnation: UUID, head: int, generation: UUID | None
) -> UUID:
    return uuid5(NAMESPACE_URL, f"reconcile:{tenant}:{item}:{incarnation}:{head}:{generation}")


def request_items(
    engine: Engine,
    tenant: str,
    source: str,
    item_ids: list[str],
    reason: str = "on_demand",
) -> int:
    if not 1 <= len(item_ids) <= 100 or len(set(item_ids)) != len(item_ids):
        raise ValueError("Request between 1 and 100 unique item IDs")
    with worker_transaction(engine, tenant) as connection:
        canonical_rows = (
            connection.execute(
                text("""SELECT c.* FROM platform.canonical_item c
            JOIN platform.tenant t USING (tenant_id,placement_bucket)
            WHERE c.tenant_id=:tenant AND c.source_id=:source
              AND c.item_id=ANY(CAST(:items AS text[])) ORDER BY c.item_id"""),
                {"tenant": tenant, "source": source, "items": item_ids},
            )
            .mappings()
            .all()
        )
        generations: list[tuple[UUID | None, int | None]] = [
            (row[0], row[1])
            for row in connection.execute(
                text("""SELECT generation_id,epoch FROM platform.search_generation
                WHERE tenant_id=:tenant AND state IN ('building','active') ORDER BY generation_id"""),
                {"tenant": tenant},
            ).all()
        ] or [(None, None)]
        records = [
            {
                "placement_bucket": canonical["placement_bucket"],
                "work_id": str(
                    stable_id(
                        tenant,
                        canonical["item_id"],
                        canonical["incarnation"],
                        canonical["head_revision"],
                        generation,
                    )
                ),
                "item_id": canonical["item_id"],
                "incarnation": str(canonical["incarnation"]),
                "canonical_head_revision": canonical["head_revision"],
                "desired_lifecycle": canonical["lifecycle"],
                "generation_id": None if generation is None else str(generation),
                "generation_epoch": epoch,
            }
            for canonical in canonical_rows
            for generation, epoch in generations
        ]
        if not records:
            return 0
        params = {
            "tenant": tenant,
            "source": source,
            "reason": reason[:128],
            "records": canonical_json(records),
            "ids": [r["work_id"] for r in records],
        }
        inserted = (
            connection.execute(
                text("""INSERT INTO platform.reconciliation_work
            (placement_bucket,tenant_id,source_id,work_id,item_id,incarnation,
             canonical_head_revision,desired_lifecycle,generation_id,generation_epoch,reason)
            SELECT r.placement_bucket,:tenant,:source,r.work_id,r.item_id,r.incarnation,
              r.canonical_head_revision,r.desired_lifecycle,r.generation_id,r.generation_epoch,:reason
            FROM jsonb_to_recordset(CAST(:records AS jsonb)) AS r(
              placement_bucket smallint,work_id uuid,item_id text,incarnation uuid,
              canonical_head_revision bigint,desired_lifecycle text,generation_id uuid,
              generation_epoch bigint)
            ON CONFLICT DO NOTHING RETURNING work_id"""),
                params,
            )
            .scalars()
            .all()
        )
        # Deterministic rows are reopened only after a prior completed evaluation.
        # A runnable or leased row remains unchanged, including its retry/lease fences.
        reopened = (
            connection.execute(
                text("""UPDATE platform.reconciliation_work SET state='pending',
            completed_at=NULL,next_attempt_at=clock_timestamp(),reason=:reason,
            observed_state='{}'::jsonb,repair_action='{}'::jsonb
            WHERE tenant_id=:tenant AND source_id=:source
              AND work_id=ANY(CAST(:ids AS uuid[]))
              AND state IN ('healthy','repair_enqueued') RETURNING work_id"""),
                params,
            )
            .scalars()
            .all()
        )
    return len(inserted) + len(reopened)


def discover_batch(
    engine: Engine, tenant: str, source: str, limit: int = 100, *, minimum_interval: float = 0
) -> int:
    if not 1 <= limit <= 1000:
        raise ValueError("Invalid discovery batch")
    with worker_transaction(engine, tenant) as connection:
        placement = connection.execute(
            text("SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:tenant"),
            {"tenant": tenant},
        ).scalar_one()
        cursor = connection.execute(
            text("""INSERT INTO platform.reconciliation_cursor
            (placement_bucket,tenant_id,source_id) VALUES (:bucket,:tenant,:source)
            ON CONFLICT DO NOTHING RETURNING last_item_id"""),
            {"bucket": placement, "tenant": tenant, "source": source},
        ).scalar_one_or_none()
        if cursor is None:
            cursor = connection.execute(
                text("""SELECT last_item_id FROM platform.reconciliation_cursor
                WHERE tenant_id=:tenant AND source_id=:source
                  AND updated_at<=clock_timestamp()-:interval*interval '1 second'
                FOR UPDATE SKIP LOCKED"""),
                {"tenant": tenant, "source": source, "interval": minimum_interval},
            ).scalar_one_or_none()
            if cursor is None:
                return 0
        items = list(
            connection.execute(
                text("""SELECT item_id FROM platform.canonical_item
                WHERE tenant_id=:tenant AND source_id=:source AND item_id>:cursor
                ORDER BY item_id LIMIT :limit"""),
                {"tenant": tenant, "source": source, "cursor": cursor, "limit": limit},
            ).scalars()
        )
        next_cursor = items[-1] if items else ""
        connection.execute(
            text("""UPDATE platform.reconciliation_cursor SET last_item_id=:cursor,
            cycle=cycle+:cycle,updated_at=clock_timestamp()
            WHERE tenant_id=:tenant AND source_id=:source"""),
            {
                "tenant": tenant,
                "source": source,
                "cursor": next_cursor,
                "cycle": int(not items),
            },
        )
    return sum(
        request_items(engine, tenant, source, items[offset : offset + 100], "bounded_scan")
        for offset in range(0, len(items), 100)
    )


def claim(engine: Engine, tenant: str, worker: str, lease: int = 30) -> dict[str, Any] | None:
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
                SELECT placement_bucket,tenant_id,work_id FROM platform.reconciliation_work
                WHERE tenant_id=:tenant AND state IN ('pending','retry_wait','waiting','processing')
                  AND ((state IN ('pending','retry_wait','waiting')
                  AND next_attempt_at<=clock_timestamp()) OR
                  (state='processing' AND lease_until<=clock_timestamp()))
                ORDER BY next_attempt_at,item_id,work_id FOR UPDATE SKIP LOCKED LIMIT 1)
                UPDATE platform.reconciliation_work w SET state='processing',worker_id=:worker,
                  lease_token=:token,lease_until=clock_timestamp()+:lease*interval '1 second',
                  attempts=w.attempts+1 FROM candidate c
                WHERE w.placement_bucket=c.placement_bucket AND w.tenant_id=c.tenant_id
                  AND w.work_id=c.work_id RETURNING w.*"""),
                {"tenant": tenant, "worker": worker, "token": uuid4(), "lease": lease},
            )
            .mappings()
            .one_or_none()
        )
    return None if row is None else dict(row)


OWNED = """placement_bucket=:placement_bucket AND tenant_id=:tenant_id AND work_id=:work_id
AND state='processing' AND worker_id=:worker_id AND lease_token=:lease_token
AND lease_until>clock_timestamp()"""


def _finish(connection: Any, work: dict[str, Any], state: str, observed: Any, repair: Any) -> bool:
    return (
        connection.execute(
            text(
                """UPDATE platform.reconciliation_work SET state=:result,
            observed_state=CAST(:observed AS jsonb),repair_action=CAST(:repair AS jsonb),
            completed_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL,
            consecutive_failures=CASE WHEN :result IN ('healthy','repair_enqueued')
              THEN 0 ELSE consecutive_failures END
            WHERE """
                + OWNED
                + " RETURNING 1"
            ),
            {
                **work,
                "result": state,
                "observed": json.dumps(observed),
                "repair": json.dumps(repair),
            },
        ).scalar_one_or_none()
        is not None
    )


def finish(engine: Engine, work: dict[str, Any], state: str, observed: Any, repair: Any) -> bool:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        return _finish(connection, work, state, observed, repair)


def retry(engine: Engine, work: dict[str, Any], code: str, maximum: int = 8) -> bool:
    if maximum < 1:
        raise ValueError("Retry maximum must be positive")
    # Lifetime claims include successful rediscovery and crashed leases. Only
    # failures committed by the current lease count towards this retry budget.
    with worker_transaction(engine, work["tenant_id"]) as connection:
        return (
            connection.execute(
                text(
                    """UPDATE platform.reconciliation_work SET
            state=CASE WHEN consecutive_failures+1>=:maximum
              THEN 'quarantined' ELSE 'retry_wait' END,
            consecutive_failures=consecutive_failures+1,
            next_attempt_at=clock_timestamp()+
              LEAST(300,power(2,LEAST(consecutive_failures+1,8))) * interval '1 second',
            last_error_code=:code,
            first_failure_at=COALESCE(first_failure_at,clock_timestamp()),
            last_failure_at=clock_timestamp(),
            completed_at=CASE WHEN consecutive_failures+1>=:maximum
              THEN clock_timestamp() ELSE NULL END,
            worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE """
                    + OWNED
                    + " RETURNING 1"
                ),
                {
                    **work,
                    "code": code[:64],
                    "maximum": maximum,
                },
            ).scalar_one_or_none()
            is not None
        )


def _projection_repair(connection: Any, work: dict[str, Any], canonical: Any) -> None:
    reopened = (
        connection.execute(
            text("""UPDATE platform.outbox SET state='pending',completed_at=NULL,
        projected_revision=NULL,projected_head_revision=NULL,next_attempt_at=clock_timestamp(),
        last_error_code=NULL,last_error_at=NULL,worker_id=NULL,lease_token=NULL,lease_until=NULL
        WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id AND item_id=:item_id AND incarnation=:incarnation
          AND target_head_revision>=:canonical_head_revision AND state IN ('completed','superseded')
        RETURNING 1"""),
            work,
        )
        .scalars()
        .first()
    )
    if reopened is not None:
        return
    connection.execute(
        text("""INSERT INTO platform.outbox
        (placement_bucket,tenant_id,source_id,work_id,reconciliation_id,kind,item_id,
         incarnation,target_head_revision,placement_epoch,created_at)
        SELECT :placement_bucket,:tenant_id,:source_id,:new_work,:work_id,
          'item_projection_requested',:item_id,:incarnation,:canonical_head_revision,
          t.placement_epoch,clock_timestamp() FROM platform.tenant t WHERE t.tenant_id=:tenant_id
          AND NOT EXISTS (SELECT 1 FROM platform.outbox o WHERE o.placement_bucket=:placement_bucket AND o.tenant_id=:tenant_id
            AND o.item_id=:item_id AND o.incarnation=:incarnation
            AND o.target_head_revision>=:canonical_head_revision
            AND o.state IN ('pending','processing','retry_wait','completed'))
        ON CONFLICT DO NOTHING"""),
        {**work, "new_work": uuid5(NAMESPACE_URL, "projection:" + str(work["work_id"]))},
    )


def evaluate(engine: Engine, adapter: OpenSearch, work: dict[str, Any]) -> bool:
    try:
        observed: dict[str, Any] = {}
        repairs: list[str] = []
        with worker_transaction(engine, work["tenant_id"]) as connection:
            owned = connection.execute(
                text("SELECT 1 FROM platform.reconciliation_work WHERE " + OWNED + " FOR UPDATE"),
                work,
            ).scalar_one_or_none()
            canonical = (
                connection.execute(
                    text("""SELECT c.*,t.placement_epoch FROM platform.canonical_item c
                    JOIN platform.tenant t USING (tenant_id,placement_bucket)
                    WHERE c.tenant_id=:tenant_id AND c.source_id=:source_id AND c.item_id=:item_id"""),
                    work,
                )
                .mappings()
                .one_or_none()
            )
            if owned is None:
                return False
            if (
                canonical is None
                or canonical["incarnation"] != work["incarnation"]
                or canonical["head_revision"] != work["canonical_head_revision"]
            ):
                return _finish(connection, work, "superseded", {"canonical": "changed"}, {})
            generation = None
            if work["generation_id"] is not None:
                generation = (
                    connection.execute(
                        text("""SELECT * FROM platform.search_generation WHERE tenant_id=:tenant_id
                        AND generation_id=:generation_id"""),
                        work,
                    )
                    .mappings()
                    .one_or_none()
                )
                if (
                    generation is None
                    or generation["state"] == "retired"
                    or generation["epoch"] != work["generation_epoch"]
                ):
                    return _finish(connection, work, "superseded", {"generation": "retired"}, {})
            materialization = (
                connection.execute(
                    text("""SELECT * FROM platform.item_materialization
                    WHERE tenant_id=:tenant_id AND item_id=:item_id"""),
                    work,
                )
                .mappings()
                .one_or_none()
            )
            observed["materialization"] = (
                None
                if materialization is None
                else {
                    "incarnation": str(materialization["incarnation"]),
                    "head": materialization["source_head_revision"],
                }
            )
            if (
                materialization is not None
                and materialization["source_head_revision"] > canonical["head_revision"]
            ):
                return _finish(
                    connection,
                    work,
                    "quarantined",
                    observed,
                    {"error": "IMPOSSIBLE_FUTURE_REVISION"},
                )
            # Catalog references/offer/inventory content can change without an
            # item head change. Reconstruct only in this bounded background job
            # so a lost fanout cannot be mistaken for healthy convergence.
            from search_platform.catalog.projection import assemble

            expected_catalog = (
                assemble(connection, canonical) if canonical["lifecycle"] != "tombstoned" else None
            )
            dependency_drift = materialization is not None and canonical_json(
                materialization["document"].get("catalog") or None
            ) != canonical_json(expected_catalog or None)
            observed["catalog_dependencies_current"] = not dependency_drift
            if (
                materialization is None
                or dependency_drift
                or materialization["incarnation"] != canonical["incarnation"]
                or materialization["source_head_revision"] != canonical["head_revision"]
                or materialization["document"].get("lifecycle") != canonical["lifecycle"]
            ):
                _projection_repair(connection, work, canonical)
                repairs.append("projection_work")
            else:
                lock_tenant(connection, work["tenant_id"])
                enqueue(connection, work["tenant_id"], work["item_id"])
                if generation is not None:
                    index = (
                        connection.execute(
                            text("""SELECT * FROM platform.index_progress WHERE tenant_id=:tenant_id
                            AND generation_id=:generation_id AND item_id=:item_id"""),
                            work,
                        )
                        .mappings()
                        .one_or_none()
                    )
                    current_index = index is not None and all(
                        (
                            index["projection_revision"] == materialization["projection_revision"],
                            index["canonical_revision"] == canonical["head_revision"],
                            index["incarnation"] == canonical["incarnation"],
                            index["materialization_hash"] == materialization["content_hash"],
                        )
                    )
                    from search_platform.indexing.document import (
                        generation_catalog_schema,
                        generation_grouping,
                        generation_has_catalog,
                    )

                    document = convert(
                        materialization["document"],
                        work["tenant_id"],
                        work["item_id"],
                        canonical["incarnation"],
                        canonical["head_revision"],
                        materialization["projection_revision"],
                        materialization["content_hash"],
                        source_id=canonical["source_id"],
                        grouping=generation_grouping(
                            connection, work["tenant_id"], work["generation_id"]
                        ),
                        catalog_schema=generation_catalog_schema(
                            connection, work["tenant_id"], work["generation_id"]
                        ),
                        include_catalog=generation_has_catalog(
                            connection, work["tenant_id"], work["generation_id"]
                        ),
                    )
                    remote = adapter.get(work["generation_id"], work["tenant_id"], work["item_id"])
                    remote_current = remote is not None and remote.get("_source") == document
                    observed["index"] = {"progress": current_index, "document": remote_current}
                    if not current_index or not remote_current:
                        connection.execute(
                            text("""UPDATE platform.index_work SET state='pending',completed_at=NULL,
                            next_attempt_at=clock_timestamp(),last_error_code=NULL,
                            worker_id=NULL,lease_token=NULL,lease_until=NULL
                            WHERE tenant_id=:tenant_id AND generation_id=:generation_id
                              AND item_id=:item_id AND projection_revision=:revision
                              AND state IN ('completed','cancelled','quarantined')"""),
                            {**work, "revision": materialization["projection_revision"]},
                        )
                        repairs.append("index_work")
                    else:
                        visibility = (
                            connection.execute(
                                text("""SELECT * FROM platform.visibility_progress
                                WHERE tenant_id=:tenant_id AND generation_id=:generation_id
                                  AND item_id=:item_id"""),
                                work,
                            )
                            .mappings()
                            .one_or_none()
                        )
                        visible = visibility is not None and all(
                            (
                                visibility["projection_revision"]
                                == materialization["projection_revision"],
                                visibility["canonical_revision"] == canonical["head_revision"],
                                visibility["incarnation"] == canonical["incarnation"],
                                visibility["materialization_hash"]
                                == materialization["content_hash"],
                            )
                        )
                        observed["visibility"] = visible
                        if not visible:
                            digest = (
                                "sha256:"
                                + hashlib.sha256(canonical_json(document).encode()).hexdigest()
                            )
                            connection.execute(
                                text("""INSERT INTO platform.visibility_work
                                (placement_bucket,tenant_id,generation_id,item_id,projection_revision,
                                 generation_epoch,incarnation,canonical_revision,materialization_hash,
                                 document_hash) VALUES (:placement_bucket,:tenant_id,:generation_id,
                                 :item_id,:revision,:generation_epoch,:incarnation,
                                 :canonical_head_revision,:hash,:document_hash)
                                ON CONFLICT DO NOTHING"""),
                                {
                                    **work,
                                    "revision": materialization["projection_revision"],
                                    "hash": materialization["content_hash"],
                                    "document_hash": digest,
                                },
                            )
                            connection.execute(
                                text("""UPDATE platform.visibility_work SET state='pending',
                                completed_at=NULL,next_attempt_at=clock_timestamp(),
                                last_error_code=NULL,worker_id=NULL,lease_token=NULL,lease_until=NULL
                                WHERE tenant_id=:tenant_id AND generation_id=:generation_id
                                  AND item_id=:item_id AND projection_revision=:revision
                                  AND state IN ('completed','cancelled','quarantined')"""),
                                {**work, "revision": materialization["projection_revision"]},
                            )
                            repairs.append("visibility_work")
        return finish(
            engine,
            work,
            "repair_enqueued" if repairs else "healthy",
            observed,
            {"enqueued": repairs},
        )
    except EngineFailure as exc:
        return retry(engine, work, exc.code)
    except Exception:
        return retry(engine, work, "RECONCILIATION_FAILED")
