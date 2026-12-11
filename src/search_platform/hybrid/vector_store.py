"""Generation-fenced resource allocation and bounded derived index reconciliation."""

from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from search_platform.configuration.compiled_index_construction import (
    _load_artifact,
    _verify_plan_binding,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.hybrid import store
from search_platform.hybrid.vector_contract import VectorTarget, document_version
from search_platform.indexing.store import lock_tenant
from search_platform.projection.store import LeaseLost, worker_transaction


def current(connection: Connection, target: VectorTarget) -> None:
    binding = store.generation(connection, target.tenant_id, target.generation_id)
    if (
        not binding["enabled"]
        or binding["generation_state"] not in ("building", "active")
        or binding["generation_version"] != target.generation_version
        or binding["generation_epoch"] != target.generation_epoch
        or binding["control_epoch"] != target.control_epoch
        or store.verified_manifest(binding).space_id != target.manifest.space_id
    ):
        raise LeaseLost()


def allocate(
    engine: Engine, tenant: str, generation: UUID
) -> tuple[VectorTarget, str | None] | None:
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        binding = store.generation(connection, tenant, generation)
        if not binding["enabled"] or binding["generation_state"] not in ("building", "active"):
            return None
        row = (
            connection.execute(
                text(
                    "SELECT * FROM platform.search_generation WHERE tenant_id=:tenant AND generation_id=:generation"
                ),
                {"tenant": tenant, "generation": generation},
            )
            .mappings()
            .one()
        )
        if row["generation_plan_id"] is None:
            raise AcceptanceError(
                409,
                "COMPILED_PROFILE_REQUIRED",
                "Vector indexing requires a managed compiled generation.",
            )
        _verify_plan_binding(connection, row)
        artifact = _load_artifact(connection, row)
        target = VectorTarget(
            tenant,
            row["placement_bucket"],
            generation,
            row["version"],
            row["epoch"],
            binding["control_epoch"],
            store.verified_manifest(binding),
            artifact,
        )
        parameters = {
            **target.ownership,
            "placement_bucket": target.placement_bucket,
            "generation_id": generation,
            "name": target.name,
            "mapping": target.mapping_digest,
        }
        connection.execute(
            text("""INSERT INTO platform.hybrid_vector_index
          (placement_bucket,tenant_id,generation_id,physical_index,generation_version,generation_epoch,
           control_epoch,space_id,compiled_semantic_digest,mapping_digest)
          VALUES(:placement_bucket,:tenant_id,:generation_id,:name,:generation_version,:generation_epoch,
            :control_epoch,:space_id,:compiled_semantic_digest,:mapping) ON CONFLICT DO NOTHING"""),
            parameters,
        )
        saved = (
            connection.execute(
                text("SELECT * FROM platform.hybrid_vector_index WHERE physical_index=:name"),
                parameters,
            )
            .mappings()
            .one()
        )
        if (
            any(
                saved[key] != parameters[key]
                for key in ("tenant_id", "generation_id", "space_id", "compiled_semantic_digest")
            )
            or saved["mapping_digest"] != target.mapping_digest
        ):
            raise ValueError("vector resource provenance mismatch")
        return target, saved["physical_uuid"]


def pin_uuid(engine: Engine, target: VectorTarget, physical_uuid: str) -> None:
    with worker_transaction(engine, target.tenant_id) as connection:
        lock_tenant(connection, target.tenant_id)
        current(connection, target)
        saved = connection.execute(
            text("""UPDATE platform.hybrid_vector_index SET physical_uuid=:uuid
          WHERE tenant_id=:tenant AND generation_id=:generation AND physical_index=:name
            AND (physical_uuid IS NULL OR physical_uuid=:uuid) RETURNING 1"""),
            {
                "tenant": target.tenant_id,
                "generation": target.generation_id,
                "name": target.name,
                "uuid": physical_uuid,
            },
        ).scalar_one_or_none()
        if saved is None:
            raise ValueError("vector physical index incarnation changed")


def batch(engine: Engine, target: VectorTarget, limit: int) -> list[dict[str, Any]]:
    if not 1 <= limit <= 64:
        raise ValueError("invalid vector publication batch")
    with worker_transaction(engine, target.tenant_id) as connection:
        current(connection, target)
        rows = (
            connection.execute(
                text("""WITH candidates AS (
          SELECT m.*,i.source_id,c.vector,w.input_sha256,
            (c.vector IS NOT NULL AND m.document->>'lifecycle'='active') AS vector_ready,
            p.document_version AS published_version
          FROM platform.item_materialization m
          JOIN platform.canonical_item i USING(placement_bucket,tenant_id,item_id)
          LEFT JOIN platform.hybrid_embedding_work w ON w.placement_bucket=m.placement_bucket
            AND w.tenant_id=m.tenant_id AND w.item_id=m.item_id AND w.generation_id=:generation
            AND w.generation_version=:version AND w.generation_epoch=:epoch AND w.control_epoch=:control
            AND w.projection_revision=m.projection_revision AND w.incarnation=m.incarnation
            AND w.state='completed'
          LEFT JOIN platform.hybrid_embedding_cache c ON c.placement_bucket=w.placement_bucket
            AND c.tenant_id=w.tenant_id AND c.source_id=w.source_id AND c.space_id=w.space_id
            AND c.input_sha256=w.result_input_sha256
          LEFT JOIN platform.hybrid_vector_progress p ON p.placement_bucket=m.placement_bucket
            AND p.tenant_id=m.tenant_id AND p.item_id=m.item_id AND p.physical_index=:name
          WHERE m.tenant_id=:tenant AND m.placement_bucket=:bucket)
          SELECT * FROM candidates WHERE published_version IS NULL
            OR published_version < projection_revision::numeric*2 + CASE WHEN vector_ready THEN 1 ELSE 0 END
          ORDER BY item_id LIMIT :limit"""),
                {
                    "tenant": target.tenant_id,
                    "bucket": target.placement_bucket,
                    "generation": target.generation_id,
                    "version": target.generation_version,
                    "epoch": target.generation_epoch,
                    "control": target.control_epoch,
                    "name": target.name,
                    "limit": limit,
                },
            )
            .mappings()
            .all()
        )
    result = []
    for row in rows:
        value = dict(row)
        value["vector"] = value["vector"] if value["vector_ready"] else None
        value["document_version"] = document_version(
            value["projection_revision"], value["vector_ready"]
        )
        result.append(value)
    return result


def record(
    engine: Engine,
    target: VectorTarget,
    row: dict[str, Any],
    digest: str,
    *,
    error: str | None = None,
) -> None:
    with worker_transaction(engine, target.tenant_id) as connection:
        lock_tenant(connection, target.tenant_id)
        current(connection, target)
        live = connection.execute(
            text("""SELECT 1 FROM platform.item_materialization
          WHERE tenant_id=:tenant AND placement_bucket=:bucket AND item_id=:item
            AND projection_revision=:revision AND incarnation=:incarnation AND content_hash=:hash"""),
            {
                "tenant": target.tenant_id,
                "bucket": target.placement_bucket,
                "item": row["item_id"],
                "revision": row["projection_revision"],
                "incarnation": row["incarnation"],
                "hash": row["content_hash"],
            },
        ).scalar_one_or_none()
        if live is None:
            raise LeaseLost()
        connection.execute(
            text("""INSERT INTO platform.hybrid_vector_progress
          (placement_bucket,tenant_id,generation_id,physical_index,item_id,document_version,document_sha256,state,error_code)
          VALUES(:bucket,:tenant,:generation,:name,:item,:version,:digest,:state,:error)
          ON CONFLICT(placement_bucket,tenant_id,generation_id,physical_index,item_id) DO UPDATE SET
            document_version=excluded.document_version,document_sha256=excluded.document_sha256,
            state=excluded.state,error_code=excluded.error_code,recorded_at=clock_timestamp()
          WHERE platform.hybrid_vector_progress.document_version<excluded.document_version"""),
            {
                "bucket": target.placement_bucket,
                "tenant": target.tenant_id,
                "generation": target.generation_id,
                "name": target.name,
                "item": row["item_id"],
                "version": row["document_version"],
                "digest": digest,
                "state": "quarantined" if error else "indexed",
                "error": error,
            },
        )
