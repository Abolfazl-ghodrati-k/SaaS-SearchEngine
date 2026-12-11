"""Durable bounded embedding work. No encoder I/O inside database transactions."""

import json
import math
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.hybrid.contracts import CapturedVector, EmbeddingManifest
from search_platform.hybrid.materialized import embedding_input
from search_platform.indexing.store import lock_tenant
from search_platform.projection.store import LeaseLost, worker_transaction

KEY = "tenant_id=:tenant_id AND generation_id=:generation_id AND item_id=:item_id AND placement_bucket=:placement_bucket"
OWNED = (
    KEY + " AND state='processing' AND lease_token=:lease_token AND lease_until>clock_timestamp()"
)


def generation(connection: Connection, tenant: str, identity: UUID) -> dict[str, Any]:
    row = (
        connection.execute(
            text("""SELECT g.placement_bucket,g.tenant_id,g.generation_id,
      g.state AS generation_state,g.epoch AS generation_epoch,g.version AS generation_version,
      h.manifest,h.space_id,h.enabled,h.control_epoch
      FROM platform.search_generation g LEFT JOIN platform.hybrid_generation h
        USING(placement_bucket,tenant_id,generation_id)
      WHERE g.tenant_id=:tenant AND g.generation_id=:generation"""),
            {"tenant": tenant, "generation": identity},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AcceptanceError(404, "GENERATION_NOT_FOUND", "Generation is unavailable.")
    return dict(row)


def verified_manifest(binding: dict[str, Any]) -> EmbeddingManifest:
    manifest = EmbeddingManifest.model_validate(binding["manifest"])
    if manifest.space_id != binding["space_id"] or manifest.recipe_version != "materialized-text-1":
        raise ValueError("embedding generation manifest is incompatible")
    return manifest


def bind(
    engine: Engine,
    tenant: str,
    identity: UUID,
    manifest: EmbeddingManifest,
    *,
    enabled: bool = False,
) -> None:
    if manifest.recipe_version != "materialized-text-1":
        raise ValueError("generation embeddings require materialized-text-1")
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        row = generation(connection, tenant, identity)
        if row["manifest"] is not None:
            if row["space_id"] != manifest.space_id or row["manifest"] != manifest.model_dump(
                mode="json"
            ):
                raise AcceptanceError(
                    409,
                    "EMBEDDING_MANIFEST_CONFLICT",
                    "Use a new generation for a different embedding space.",
                )
            return  # An exact bind retry never changes the enable switch.
        if row["generation_state"] not in ("creating", "building", "active"):
            raise AcceptanceError(
                409, "GENERATION_NOT_WRITABLE", "Generation cannot accept embedding work."
            )
        connection.execute(
            text("""INSERT INTO platform.hybrid_generation
          (placement_bucket,tenant_id,generation_id,space_id,manifest,enabled)
          VALUES(:bucket,:tenant,:generation,:space,CAST(:manifest AS jsonb),:enabled)"""),
            {
                "bucket": row["placement_bucket"],
                "tenant": tenant,
                "generation": identity,
                "space": manifest.space_id,
                "manifest": manifest.model_dump_json(),
                "enabled": enabled,
            },
        )


def set_enabled(engine: Engine, tenant: str, identity: UUID, enabled: bool) -> None:
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        row = generation(connection, tenant, identity)
        if row["manifest"] is None:
            raise AcceptanceError(409, "EMBEDDING_NOT_BOUND", "Bind an embedding manifest first.")
        if enabled and row["generation_state"] not in ("creating", "building", "active"):
            raise AcceptanceError(
                409, "GENERATION_NOT_WRITABLE", "Generation cannot accept embedding work."
            )
        connection.execute(
            text("""UPDATE platform.hybrid_generation
          SET enabled=:enabled,control_epoch=control_epoch+1
          WHERE tenant_id=:tenant AND generation_id=:generation AND enabled<>:enabled"""),
            {"tenant": tenant, "generation": identity, "enabled": enabled},
        )


def sync_current(engine: Engine, tenant: str, identity: UUID, limit: int = 32) -> int:
    """Repeated bounded reconciliation sees updates regardless of item ID or commit order."""
    if not 1 <= limit <= 64:
        raise ValueError("invalid embedding reconciliation batch")
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        binding = generation(connection, tenant, identity)
        if not binding["enabled"] or binding["generation_state"] not in ("building", "active"):
            return 0
        manifest = verified_manifest(binding)
        rows = (
            connection.execute(
                text("""SELECT m.*,i.source_id FROM platform.item_materialization m
          JOIN platform.canonical_item i USING(placement_bucket,tenant_id,item_id)
          LEFT JOIN platform.hybrid_embedding_work w ON w.placement_bucket=m.placement_bucket
            AND w.tenant_id=m.tenant_id AND w.item_id=m.item_id AND w.generation_id=:generation
          WHERE m.tenant_id=:tenant AND m.placement_bucket=:bucket
            AND (w.item_id IS NULL OR w.projection_revision<m.projection_revision
              OR w.generation_epoch<>:epoch OR w.generation_version<>:version OR w.control_epoch<>:control)
          ORDER BY m.item_id LIMIT :limit"""),
                {
                    "tenant": tenant,
                    "generation": identity,
                    "bucket": binding["placement_bucket"],
                    "epoch": binding["generation_epoch"],
                    "version": binding["generation_version"],
                    "control": binding["control_epoch"],
                    "limit": limit,
                },
            )
            .mappings()
            .all()
        )
        for materialization in rows:
            row = dict(materialization)
            error = None
            try:
                content, fingerprint = embedding_input(row, manifest)
                state = "pending" if content is not None else "skipped"
            except (ValueError, KeyError, TypeError):
                content, fingerprint, state, error = (
                    None,
                    None,
                    "quarantined",
                    "EMBEDDING_INPUT_INVALID",
                )
            connection.execute(
                text("""INSERT INTO platform.hybrid_embedding_work
              (placement_bucket,tenant_id,generation_id,item_id,source_id,space_id,generation_epoch,generation_version,
               control_epoch,incarnation,projection_revision,input_text,input_sha256,state,last_error_code)
              VALUES(:bucket,:tenant,:generation,:item,:source,:space,:epoch,:version,:control,:incarnation,
                :revision,:content,:fingerprint,:state,:error)
              ON CONFLICT(placement_bucket,tenant_id,generation_id,item_id) DO UPDATE SET
                source_id=excluded.source_id,generation_epoch=excluded.generation_epoch,
                generation_version=excluded.generation_version,
                control_epoch=excluded.control_epoch,incarnation=excluded.incarnation,
                projection_revision=excluded.projection_revision,input_text=excluded.input_text,
                input_sha256=excluded.input_sha256,state=excluded.state,last_error_code=excluded.last_error_code,
                result_input_sha256=NULL,completed_at=NULL,worker_id=NULL,lease_token=NULL,lease_until=NULL,
                attempts=0,next_attempt_at=clock_timestamp()"""),
                {
                    "bucket": row["placement_bucket"],
                    "tenant": tenant,
                    "generation": identity,
                    "item": row["item_id"],
                    "source": row["source_id"],
                    "space": manifest.space_id,
                    "epoch": binding["generation_epoch"],
                    "version": binding["generation_version"],
                    "control": binding["control_epoch"],
                    "incarnation": row["incarnation"],
                    "revision": row["projection_revision"],
                    "content": content,
                    "fingerprint": fingerprint,
                    "state": state,
                    "error": error,
                },
            )
        return len(rows)


def claim(
    engine: Engine, tenant: str, identity: UUID, worker: str, *, lease: int = 60, retries: int = 5
) -> dict[str, Any] | None:
    if not 1 <= lease <= 300 or not 1 <= retries <= 20 or not 1 <= len(worker) <= 128:
        raise ValueError("invalid embedding worker limits")
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        binding = generation(connection, tenant, identity)
        if not binding["enabled"] or binding["generation_state"] not in ("building", "active"):
            return None
        verified_manifest(binding)
        parameters = {
            "tenant": tenant,
            "generation": identity,
            "epoch": binding["generation_epoch"],
            "version": binding["generation_version"],
            "control": binding["control_epoch"],
            "worker": worker,
            "lease": lease,
            "token": uuid4(),
            "retries": retries,
        }
        connection.execute(
            text("""UPDATE platform.hybrid_embedding_work SET state='quarantined',
          worker_id=NULL,lease_token=NULL,lease_until=NULL,last_error_code='EMBEDDING_RETRY_EXHAUSTED'
          WHERE tenant_id=:tenant AND generation_id=:generation AND attempts>=:retries
            AND (state IN ('pending','retry_wait')
              OR (state='processing' AND lease_until<=clock_timestamp()))"""),
            parameters,
        )
        row = (
            connection.execute(
                text("""WITH candidate AS (
          SELECT placement_bucket,tenant_id,generation_id,item_id FROM platform.hybrid_embedding_work
          WHERE tenant_id=:tenant AND generation_id=:generation
            AND generation_epoch=:epoch AND generation_version=:version AND control_epoch=:control AND attempts<:retries
            AND ((state IN ('pending','retry_wait') AND next_attempt_at<=clock_timestamp())
              OR (state='processing' AND lease_until<=clock_timestamp()))
          ORDER BY next_attempt_at,item_id FOR UPDATE SKIP LOCKED LIMIT 1)
          UPDATE platform.hybrid_embedding_work w SET state='processing',attempts=w.attempts+1,
            worker_id=:worker,lease_token=:token,lease_until=clock_timestamp()+:lease*interval '1 second'
          FROM candidate c WHERE (w.placement_bucket,w.tenant_id,w.generation_id,w.item_id)=
            (c.placement_bucket,c.tenant_id,c.generation_id,c.item_id) RETURNING w.*"""),
                parameters,
            )
            .mappings()
            .one_or_none()
        )
        return {**dict(row), "manifest": binding["manifest"]} if row is not None else None


def cached(engine: Engine, job: dict[str, Any]) -> list[float] | None:
    with worker_transaction(engine, job["tenant_id"]) as connection:
        value = connection.execute(
            text("""SELECT vector FROM platform.hybrid_embedding_cache
          WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id AND source_id=:source_id
            AND space_id=:space_id AND input_sha256=:input_sha256"""),
            job,
        ).scalar_one_or_none()
    return list(value) if value is not None else None


def finish(engine: Engine, job: dict[str, Any], vector: list[float]) -> None:
    manifest = EmbeddingManifest.model_validate(job["manifest"])
    checked = CapturedVector(id=job["item_id"], input_sha256=job["input_sha256"], vector=vector)
    # Apply the same unit-length and dimension rules as captured evaluation data.
    if len(checked.vector) != manifest.dimensions or not math.isclose(
        math.hypot(*checked.vector), 1.0, abs_tol=1e-5
    ):
        raise ValueError("invalid embedding vector")
    with worker_transaction(engine, job["tenant_id"]) as connection:
        lock_tenant(connection, job["tenant_id"])
        binding = generation(connection, job["tenant_id"], job["generation_id"])
        current = connection.execute(
            text("""SELECT 1 FROM platform.item_materialization
          WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id AND item_id=:item_id
            AND projection_revision=:projection_revision AND incarnation=:incarnation"""),
            job,
        ).scalar_one_or_none()
        owned = connection.execute(
            text("SELECT 1 FROM platform.hybrid_embedding_work WHERE " + OWNED + " FOR UPDATE"), job
        ).scalar_one_or_none()
        if (
            not binding["enabled"]
            or binding["generation_state"] not in ("building", "active")
            or binding["generation_epoch"] != job["generation_epoch"]
            or binding["generation_version"] != job["generation_version"]
            or binding["control_epoch"] != job["control_epoch"]
            or current is None
            or owned is None
        ):
            raise LeaseLost()
        verified_manifest(binding)
        connection.execute(
            text("""INSERT INTO platform.hybrid_embedding_cache
          (placement_bucket,tenant_id,source_id,space_id,input_sha256,dimensions,vector)
          VALUES(:placement_bucket,:tenant_id,:source_id,:space_id,:input_sha256,:dimensions,CAST(:vector AS jsonb))
          ON CONFLICT DO NOTHING"""),
            {
                **job,
                "dimensions": manifest.dimensions,
                "vector": json.dumps(checked.vector, allow_nan=False),
            },
        )
        cached_dimensions = connection.execute(
            text("""SELECT dimensions FROM platform.hybrid_embedding_cache
              WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id AND source_id=:source_id
                AND space_id=:space_id AND input_sha256=:input_sha256"""),
            job,
        ).scalar_one()
        if cached_dimensions != manifest.dimensions:
            raise ValueError("cached embedding dimensions do not match the manifest")
        completed = connection.execute(
            text(
                """UPDATE platform.hybrid_embedding_work SET state='completed',
          result_input_sha256=input_sha256,completed_at=clock_timestamp(),last_error_code=NULL,
          worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE """
                + OWNED
                + " RETURNING 1"
            ),
            job,
        ).scalar_one_or_none()
        if completed is None:
            raise LeaseLost()


def retry(engine: Engine, job: dict[str, Any], *, retries: int) -> None:
    with worker_transaction(engine, job["tenant_id"]) as connection:
        connection.execute(
            text(
                """UPDATE platform.hybrid_embedding_work SET
          state=CASE WHEN attempts>=:retries THEN 'quarantined' ELSE 'retry_wait' END,
          next_attempt_at=clock_timestamp()+:delay*interval '1 second',
          last_error_code='EMBEDDING_UNAVAILABLE',worker_id=NULL,lease_token=NULL,lease_until=NULL
          WHERE """
                + OWNED
            ),
            {**job, "retries": retries, "delay": min(300, 2 ** min(job["attempts"], 9))},
        )


def status(engine: Engine, tenant: str, identity: UUID) -> dict[str, Any]:
    with worker_transaction(engine, tenant) as connection:
        binding = generation(connection, tenant, identity)
        counts = (
            connection.execute(
                text("""SELECT state,count(*) AS count FROM platform.hybrid_embedding_work
          WHERE tenant_id=:tenant AND generation_id=:generation GROUP BY state"""),
                {"tenant": tenant, "generation": identity},
            )
            .mappings()
            .all()
        )
        resources = (
            connection.execute(
                text("""SELECT i.physical_index,i.physical_uuid,
          (i.generation_version=:version AND i.generation_epoch=:epoch AND i.control_epoch=:control) AS current,
          count(p.item_id) FILTER(WHERE p.state='indexed') AS indexed,
          count(p.item_id) FILTER(WHERE p.state='quarantined') AS quarantined
          FROM (SELECT * FROM platform.hybrid_vector_index WHERE tenant_id=:tenant
            AND generation_id=:generation ORDER BY created_at DESC LIMIT 16) i
          LEFT JOIN platform.hybrid_vector_progress p USING(placement_bucket,tenant_id,generation_id,physical_index)
          GROUP BY i.physical_index,i.physical_uuid,i.generation_version,i.generation_epoch,i.control_epoch,i.created_at
          ORDER BY i.created_at DESC"""),
                {
                    "tenant": tenant,
                    "generation": identity,
                    "version": binding["generation_version"],
                    "epoch": binding["generation_epoch"],
                    "control": binding["control_epoch"],
                },
            )
            .mappings()
            .all()
        )
    return {
        "generation_id": str(identity),
        "generation_state": binding["generation_state"],
        "enabled": bool(binding["enabled"]),
        "space_id": binding["space_id"],
        "control_epoch": binding["control_epoch"],
        "states": {row["state"]: row["count"] for row in counts},
        "vector_resources": [dict(row) for row in resources],
    }
