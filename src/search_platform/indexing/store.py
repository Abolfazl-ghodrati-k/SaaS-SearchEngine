"""Generation-bound durable indexing intents and fenced PostgreSQL progress."""

import hashlib
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.compiled_index import construction_body, contract_digest
from search_platform.indexing.document import canonical_json, convert
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.infrastructure.tracing import workflow
from search_platform.projection.store import LeaseLost, worker_transaction


def lock_resource(connection: Connection, generation: UUID, *, shared: bool = False) -> None:
    """Readers pin the concrete resource; creation and deletion take exclusive locks."""
    function = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    connection.execute(
        text(f"SELECT {function}(hashtextextended(:identity,0))"),
        {"identity": f"generation-resource:{generation}"},
    )


def lock_tenant(connection: Connection, tenant: str) -> None:
    connection.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": "index-generation:" + tenant},
    )


def enqueue(connection: Connection, tenant: str, item: str | None = None) -> None:
    # Caller holds the tenant generation lock. Immutable snapshots survive newer materializations.
    connection.execute(
        text("""INSERT INTO platform.index_work
        (placement_bucket,tenant_id,generation_id,item_id,projection_revision,generation_epoch,
         incarnation,canonical_revision,materialization,materialization_hash)
        SELECT m.placement_bucket,m.tenant_id,g.generation_id,m.item_id,m.projection_revision,g.epoch,
               m.incarnation,m.source_head_revision,m.document,m.content_hash
        FROM platform.item_materialization m JOIN platform.search_generation g
          ON g.tenant_id=m.tenant_id AND g.placement_bucket=m.placement_bucket
        WHERE m.tenant_id=:tenant AND (CAST(:item AS text) IS NULL OR m.item_id=:item)
          AND g.state IN ('building','active') ON CONFLICT DO NOTHING"""),
        {"tenant": tenant, "item": item},
    )


KEY = "placement_bucket=:placement_bucket AND tenant_id=:tenant_id AND generation_id=:generation_id AND item_id=:item_id AND projection_revision=:projection_revision"
OWNED = (
    KEY + " AND state='processing' AND lease_token=:lease_token AND lease_until>clock_timestamp()"
)


def transition(connection: Connection, work: dict[str, Any], state: str, reason: str) -> None:
    connection.execute(
        text("""INSERT INTO platform.index_transition
        (placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempt,state,actor,reason)
        VALUES (:placement_bucket,:tenant_id,:generation_id,:item_id,:projection_revision,
                :attempts,:state,:worker_id,:reason)"""),
        {**work, "state": state, "reason": reason},
    )


def claim(
    engine: Engine,
    tenant: str,
    worker: str,
    lease: int = 30,
    *,
    generation_id: UUID | None = None,
    item_id: str | None = None,
    projection_revision: int | None = None,
) -> dict[str, Any] | None:
    if not 1 <= lease <= 300:
        raise ValueError("Invalid lease duration")
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
            SELECT w.placement_bucket,w.tenant_id,w.generation_id,w.item_id,w.projection_revision
            FROM platform.index_work w JOIN platform.search_generation g
            USING (placement_bucket,tenant_id,generation_id)
            WHERE w.tenant_id=:tenant AND g.epoch=w.generation_epoch
              AND (CAST(:specific_generation AS uuid) IS NULL OR w.generation_id=:specific_generation)
              AND (CAST(:specific_item AS text) IS NULL OR w.item_id=:specific_item)
              AND (CAST(:specific_revision AS bigint) IS NULL OR w.projection_revision=:specific_revision)
              AND (g.state IN ('building','active') OR (g.state='retained' AND EXISTS
                (SELECT FROM platform.generation_rollback r
                 WHERE r.tenant_id=g.tenant_id AND r.target_generation_id=g.generation_id
                   AND r.target_generation_version=g.version
                   AND r.target_generation_epoch=g.epoch
                   AND r.status IN ('pending','rolling_back','retry_wait'))))
              AND (g.generation_plan_id IS NULL OR EXISTS
                (SELECT FROM platform.generation_rebuild r
                 WHERE (r.placement_bucket,r.tenant_id,r.generation_id)=
                   (g.placement_bucket,g.tenant_id,g.generation_id)
                   AND r.generation_plan_id=g.generation_plan_id
                   AND r.status IN ('pending','rebuilding','retry_wait','rebuilt')))
              AND ((w.state IN ('pending','retry_wait') AND w.next_attempt_at<=clock_timestamp())
                   OR (w.state='processing' AND w.lease_until<=clock_timestamp()))
            ORDER BY w.next_attempt_at,w.item_id,w.projection_revision
            FOR UPDATE OF w SKIP LOCKED LIMIT 1)
            UPDATE platform.index_work w SET state='processing',worker_id=:worker,lease_token=:token,
              lease_until=clock_timestamp()+:lease*interval '1 second',attempts=w.attempts+1
            FROM candidate c WHERE w.placement_bucket=c.placement_bucket AND w.tenant_id=c.tenant_id
              AND w.generation_id=c.generation_id AND w.item_id=c.item_id
              AND w.projection_revision=c.projection_revision RETURNING w.*"""),
                {
                    "tenant": tenant,
                    "worker": worker,
                    "token": uuid4(),
                    "lease": lease,
                    "specific_generation": generation_id,
                    "specific_item": item_id,
                    "specific_revision": projection_revision,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        work = dict(row)
        transition(connection, work, "processing", "claimed")
        return work


def finish(
    engine: Engine,
    work: dict[str, Any],
    document: dict[str, Any],
    checkpoint: Callable[[], None] | None = None,
) -> None:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        lock_tenant(connection, work["tenant_id"])
        generation = connection.execute(
            text("""SELECT 1 FROM platform.search_generation
            WHERE tenant_id=:tenant_id AND placement_bucket=:placement_bucket AND generation_id=:generation_id
              AND epoch=:generation_epoch AND (state IN ('building','active') OR
                (state='retained' AND EXISTS (SELECT FROM platform.generation_rollback r
                  WHERE r.tenant_id=:tenant_id
                    AND r.target_generation_id=:generation_id
                    AND r.target_generation_version=platform.search_generation.version
                    AND r.target_generation_epoch=platform.search_generation.epoch
                    AND r.status IN ('pending','rolling_back','retry_wait'))))"""),
            work,
        ).scalar_one_or_none()
        owned = connection.execute(
            text("SELECT 1 FROM platform.index_work WHERE " + OWNED + " FOR UPDATE"), work
        ).scalar_one_or_none()
        if generation is None or owned is None:
            raise LeaseLost()
        connection.execute(
            text("""INSERT INTO platform.index_progress
            (placement_bucket,tenant_id,generation_id,item_id,projection_revision,canonical_revision,
             incarnation,materialization_hash,indexed_at)
            VALUES (:placement_bucket,:tenant_id,:generation_id,:item_id,:projection_revision,
                    :canonical_revision,:incarnation,:materialization_hash,clock_timestamp())
            ON CONFLICT (placement_bucket,tenant_id,generation_id,item_id) DO UPDATE SET
              projection_revision=excluded.projection_revision,canonical_revision=excluded.canonical_revision,
              incarnation=excluded.incarnation,materialization_hash=excluded.materialization_hash,indexed_at=excluded.indexed_at
            WHERE platform.index_progress.projection_revision<excluded.projection_revision"""),
            work,
        )
        connection.execute(
            text("""INSERT INTO platform.visibility_work
            (placement_bucket,tenant_id,generation_id,item_id,projection_revision,generation_epoch,
             incarnation,canonical_revision,materialization_hash,document_hash)
            VALUES (:placement_bucket,:tenant_id,:generation_id,:item_id,:projection_revision,
                    :generation_epoch,:incarnation,:canonical_revision,:materialization_hash,:document_hash)
            ON CONFLICT DO NOTHING"""),
            {
                **work,
                "document_hash": "sha256:"
                + hashlib.sha256(canonical_json(document).encode()).hexdigest(),
            },
        )
        completed = connection.execute(
            text(
                "UPDATE platform.index_work SET state='completed',completed_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL,last_error_code=NULL WHERE "
                + OWNED
                + " RETURNING 1"
            ),
            work,
        ).scalar_one_or_none()
        if completed is None:
            raise LeaseLost()
        refresh_progress(connection, work["tenant_id"], work["item_id"])
        transition(connection, work, "completed", "engine_acknowledged")
        if checkpoint:
            checkpoint()


def refresh_progress(connection: Connection, tenant: str, item_id: str | None = None) -> None:
    # An acknowledgment changes one item's progress. Generation topology changes
    # use the default full refresh under the same tenant fence. Rewriting every
    # materialization after every item creates quadratic work and serialized WAL.
    predicate = (
        ""
        if item_id is None
        else " AND m.item_id=:item AND m.placement_bucket="
        "(SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:tenant)"
    )
    connection.execute(
        text(
            """UPDATE platform.item_materialization m SET indexing_state=CASE WHEN
        EXISTS (SELECT FROM platform.search_generation g WHERE g.tenant_id=m.tenant_id AND g.state IN ('building','active'))
        AND NOT EXISTS (SELECT FROM platform.search_generation g LEFT JOIN platform.index_progress p
          ON p.tenant_id=g.tenant_id AND p.placement_bucket=g.placement_bucket AND p.generation_id=g.generation_id
          AND p.item_id=m.item_id AND p.projection_revision>=m.projection_revision AND p.incarnation=m.incarnation
          WHERE g.tenant_id=m.tenant_id AND g.state IN ('building','active') AND p.item_id IS NULL)
        THEN 'indexed' ELSE 'pending' END WHERE m.tenant_id=:tenant"""
            + predicate
        ),
        {"tenant": tenant, "item": item_id},
    )


def retry(engine: Engine, work: dict[str, Any], code: str, terminal: bool = False) -> None:
    state = "quarantined" if terminal else "retry_wait"
    delay = min(60, 2 ** min(work["attempts"], 6))
    with worker_transaction(engine, work["tenant_id"]) as connection:
        changed = connection.execute(
            text(
                "UPDATE platform.index_work SET state=:state,last_error_code=:code,next_attempt_at=clock_timestamp()+:delay*interval '1 second',worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE "
                + OWNED
                + " RETURNING 1"
            ),
            {**work, "state": state, "code": code[:64], "delay": delay},
        ).scalar_one_or_none()
        if changed:
            transition(connection, work, state, code[:64])


@workflow("index.process")
def process(
    engine: Engine,
    adapter: OpenSearch,
    work: dict[str, Any],
    after_write: Callable[[], None] | None = None,
    before_commit: Callable[[], None] | None = None,
) -> bool:
    try:
        compiled_target: tuple[str, dict[str, Any]] | None = None
        with worker_transaction(engine, work["tenant_id"]) as connection:
            generation = (
                connection.execute(
                    text(
                        """SELECT g.*,c.source_id AS item_source_id
                    FROM platform.search_generation g JOIN platform.canonical_item c
                      ON c.tenant_id=g.tenant_id AND c.item_id=:item_id
                    WHERE g.tenant_id=:tenant_id AND g.placement_bucket=:placement_bucket
                    AND g.generation_id=:generation_id AND g.epoch=:generation_epoch
                    AND (g.state IN ('building','active') OR
                      (g.state='retained' AND EXISTS (SELECT FROM platform.generation_rollback r
                        WHERE r.tenant_id=:tenant_id
                          AND r.target_generation_id=:generation_id
                          AND r.target_generation_version=g.version
                          AND r.target_generation_epoch=g.epoch
                          AND r.status IN ('pending','rolling_back','retry_wait'))))
                    AND EXISTS(SELECT FROM platform.index_work WHERE """
                        + OWNED
                        + ")"
                    ),
                    work,
                )
                .mappings()
                .one_or_none()
            )
            if generation is None:
                raise LeaseLost()
            source_id = generation["item_source_id"]
            if generation["generation_plan_id"] is not None:
                # Lazy import preserves the foundational store/generation module boundary.
                from search_platform.configuration import compiled_index_construction

                rebuild = (
                    connection.execute(
                        text("""SELECT * FROM platform.generation_rebuild
                          WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id
                            AND generation_id=:generation_id"""),
                        work,
                    )
                    .mappings()
                    .one_or_none()
                )
                construction = (
                    connection.execute(
                        text("""SELECT * FROM platform.generation_index_construction
                          WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id
                            AND generation_id=:generation_id"""),
                        work,
                    )
                    .mappings()
                    .one_or_none()
                )
                rollback = (
                    connection.execute(
                        text("""SELECT * FROM platform.generation_rollback
                          WHERE tenant_id=:tenant_id AND target_generation_id=:generation_id
                            AND target_generation_version=:generation_version
                            AND target_generation_epoch=:generation_epoch
                            AND status IN ('pending','rolling_back','retry_wait')"""),
                        {**work, "generation_version": generation["version"]},
                    )
                    .mappings()
                    .one_or_none()
                )
                if (
                    rebuild is None
                    or construction is None
                    or rebuild["generation_plan_id"] != generation["generation_plan_id"]
                    or rebuild["physical_index"] != generation["physical_index"]
                    or (
                        generation["state"] == "building"
                        and rebuild["generation_version"] != generation["version"]
                    )
                    or rebuild["generation_epoch"] != generation["epoch"]
                    or rebuild["status"] not in ("pending", "rebuilding", "retry_wait", "rebuilt")
                    or construction["status"] != "completed"
                    or construction["verified_at"] is None
                    or construction["generation_plan_id"] != generation["generation_plan_id"]
                    or construction["physical_index"] != generation["physical_index"]
                    or (generation["state"] == "retained" and rollback is None)
                ):
                    raise EngineFailure("GENERATION_REBUILD_PROVENANCE_FAILURE", True)
                if generation["state"] == "active":
                    from search_platform.indexing.rollback import _prior_activation, _provenance

                    activation = _prior_activation(connection, generation)
                    artifact, digest = _provenance(connection, generation, activation)
                    if (
                        rebuild["status"] != "rebuilt"
                        or activation["serving_generation_version"] > generation["version"]
                    ):
                        raise EngineFailure("GENERATION_REBUILD_PROVENANCE_FAILURE", True)
                else:
                    compiled_index_construction._verify_plan_binding(connection, generation)
                    artifact = compiled_index_construction._load_artifact(connection, generation)
                    digest = contract_digest(artifact)
                if (
                    construction["index_contract_digest"] != digest
                    or rebuild["index_contract_digest"] != digest
                ):
                    raise EngineFailure("GENERATION_REBUILD_PROVENANCE_FAILURE", True)
                compiled_target = (
                    str(generation["physical_index"]),
                    construction_body(
                        artifact,
                        compiled_index_construction._ownership(generation, digest),
                    ),
                )
        document = convert(
            work["materialization"],
            work["tenant_id"],
            work["item_id"],
            work["incarnation"],
            work["canonical_revision"],
            work["projection_revision"],
            work["materialization_hash"],
            source_id=source_id,
            grouping=artifact.grouping.model_dump(mode="json")
            if compiled_target is not None and artifact.grouping is not None
            else None,
            catalog_schema=artifact.index_contract.schema_version
            if compiled_target is not None
            else "title-index-v1",
            include_catalog=compiled_target is not None
            and artifact.index_contract.schema_version.startswith("catalog-index-"),
        )
        adapter.ready()
        if compiled_target is None:
            adapter.write(
                UUID(str(work["generation_id"])), document, generation["analyzer_version"]
            )
        else:
            adapter.write_compiled(compiled_target[0], document, compiled_target[1])
        if after_write:
            after_write()
        finish(engine, work, document, before_commit)
        return True
    except LeaseLost:
        return False
    except AcceptanceError as exc:
        retry(engine, work, exc.error.code, True)
        return False
    except Exception as exc:
        retry(
            engine,
            work,
            exc.code if isinstance(exc, EngineFailure) else "INDEX_PROCESSING_FAILED",
            isinstance(exc, EngineFailure) and exc.terminal,
        )
        return False
