"""Durable search-path visibility verification for concrete generations."""

import hashlib
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text

from search_platform.indexing.document import canonical_json, convert
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import LeaseLost, worker_transaction

KEY = "placement_bucket=:placement_bucket AND tenant_id=:tenant_id AND generation_id=:generation_id AND item_id=:item_id AND projection_revision=:projection_revision"
OWNED = (
    KEY + " AND state='processing' AND lease_token=:lease_token AND lease_until>clock_timestamp()"
)


def transition(connection: Connection, work: dict[str, Any], state: str, reason: str) -> None:
    connection.execute(
        text("""INSERT INTO platform.visibility_transition
        (placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempt,state,actor,reason)
        VALUES (:placement_bucket,:tenant_id,:generation_id,:item_id,:projection_revision,
                :attempts,:state,:worker_id,:reason)"""),
        {**work, "state": state, "reason": reason},
    )


def claim(engine: Engine, tenant: str, worker: str, lease: int = 30) -> dict[str, Any] | None:
    if not 1 <= lease <= 300:
        raise ValueError("Invalid lease duration")
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
                SELECT v.placement_bucket,v.tenant_id,v.generation_id,v.item_id,v.projection_revision
                FROM platform.visibility_work v JOIN platform.search_generation g
                  USING (placement_bucket,tenant_id,generation_id)
                WHERE v.tenant_id=:tenant AND g.state IN ('building','active')
                  AND g.epoch=v.generation_epoch
                  AND ((v.state IN ('pending','retry_wait') AND v.next_attempt_at<=clock_timestamp())
                    OR (v.state='processing' AND v.lease_until<=clock_timestamp()))
                ORDER BY v.next_attempt_at,v.item_id,v.projection_revision
                FOR UPDATE OF v SKIP LOCKED LIMIT 1)
                UPDATE platform.visibility_work v SET state='processing',worker_id=:worker,
                  lease_token=:token,lease_until=clock_timestamp()+:lease*interval '1 second',
                  attempts=v.attempts+1 FROM candidate c
                WHERE v.placement_bucket=c.placement_bucket AND v.tenant_id=c.tenant_id
                  AND v.generation_id=c.generation_id AND v.item_id=c.item_id
                  AND v.projection_revision=c.projection_revision RETURNING v.*"""),
                {"tenant": tenant, "worker": worker, "token": uuid4(), "lease": lease},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        work = dict(row)
        transition(connection, work, "processing", "claimed")
        return work


def expected_document(engine: Engine, work: dict[str, Any]) -> dict[str, Any]:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        materialization = connection.execute(
            text("SELECT materialization FROM platform.index_work WHERE " + KEY), work
        ).scalar_one()
    document = convert(
        materialization,
        work["tenant_id"],
        work["item_id"],
        work["incarnation"],
        work["canonical_revision"],
        work["projection_revision"],
        work["materialization_hash"],
    )
    digest = "sha256:" + hashlib.sha256(canonical_json(document).encode()).hexdigest()
    if digest != work["document_hash"]:
        raise EngineFailure("VISIBILITY_INTENT_HASH_MISMATCH", True)
    return document


def complete(
    engine: Engine, work: dict[str, Any], checkpoint: Callable[[], None] | None = None
) -> None:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        eligible = connection.execute(
            text("""SELECT 1 FROM platform.search_generation WHERE tenant_id=:tenant_id
              AND placement_bucket=:placement_bucket AND generation_id=:generation_id
              AND epoch=:generation_epoch AND state IN ('building','active') FOR UPDATE"""),
            work,
        ).scalar_one_or_none()
        owned = connection.execute(
            text("SELECT 1 FROM platform.visibility_work WHERE " + OWNED + " FOR UPDATE"), work
        ).scalar_one_or_none()
        indexed = connection.execute(
            text("""SELECT 1 FROM platform.index_progress WHERE placement_bucket=:placement_bucket
              AND tenant_id=:tenant_id AND generation_id=:generation_id AND item_id=:item_id
              AND projection_revision>=:projection_revision AND incarnation=:incarnation
              AND materialization_hash=:materialization_hash"""),
            work,
        ).scalar_one_or_none()
        if eligible is None or owned is None or indexed is None:
            raise LeaseLost()
        connection.execute(
            text("""INSERT INTO platform.visibility_progress
            (placement_bucket,tenant_id,generation_id,item_id,projection_revision,canonical_revision,
             incarnation,materialization_hash,document_hash,visible_at)
            VALUES (:placement_bucket,:tenant_id,:generation_id,:item_id,:projection_revision,
              :canonical_revision,:incarnation,:materialization_hash,:document_hash,clock_timestamp())
            ON CONFLICT (placement_bucket,tenant_id,generation_id,item_id) DO UPDATE SET
              projection_revision=excluded.projection_revision,canonical_revision=excluded.canonical_revision,
              incarnation=excluded.incarnation,materialization_hash=excluded.materialization_hash,
              document_hash=excluded.document_hash,visible_at=excluded.visible_at
            WHERE platform.visibility_progress.projection_revision<excluded.projection_revision"""),
            work,
        )
        completed = connection.execute(
            text(
                "UPDATE platform.visibility_work SET state='completed',completed_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL,last_error_code=NULL WHERE "
                + OWNED
                + " RETURNING 1"
            ),
            work,
        ).scalar_one_or_none()
        if completed is None:
            raise LeaseLost()
        transition(connection, work, "completed", "search_visibility_proven")
        if checkpoint:
            checkpoint()


def retry(engine: Engine, work: dict[str, Any], code: str, terminal: bool = False) -> None:
    state = "quarantined" if terminal else "retry_wait"
    delay = min(60, 2 ** min(work["attempts"], 6))
    with worker_transaction(engine, work["tenant_id"]) as connection:
        changed = connection.execute(
            text(
                "UPDATE platform.visibility_work SET state=:state,last_error_code=:code,next_attempt_at=clock_timestamp()+:delay*interval '1 second',worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE "
                + OWNED
                + " RETURNING 1"
            ),
            {**work, "state": state, "code": code[:64], "delay": delay},
        ).scalar_one_or_none()
        if changed:
            transition(connection, work, state, code[:64])


def process(
    engine: Engine,
    adapter: OpenSearch,
    work: dict[str, Any],
    after_search: Callable[[], None] | None = None,
) -> bool:
    try:
        document = expected_document(engine, work)
        adapter.ready()
        if not adapter.search_visible(UUID(str(work["generation_id"])), document):
            retry(engine, work, "SEARCH_VISIBILITY_PENDING")
            return False
        if after_search:
            after_search()
        complete(engine, work)
        return True
    except LeaseLost:
        return False
    except Exception as exc:
        retry(
            engine,
            work,
            exc.code if isinstance(exc, EngineFailure) else "VISIBILITY_CHECK_FAILED",
            isinstance(exc, EngineFailure) and exc.terminal,
        )
        return False
