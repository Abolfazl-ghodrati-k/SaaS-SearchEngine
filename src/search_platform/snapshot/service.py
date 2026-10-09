"""Atomic snapshot creation, chunk staging, manifest validation, and status reads."""

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.snapshot import (
    ChunkStatus,
    SnapshotChunk,
    SnapshotComplete,
    SnapshotCreate,
    SnapshotStatus,
)
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode()).hexdigest()


def item_record(item_id: str, payload: Any) -> dict[str, Any]:
    return {"item_id": item_id, "payload": payload}


def manifest_digest(items: list[dict[str, Any]]) -> str:
    canonical = [item_record(str(item["item_id"]), item["payload"]) for item in items]
    canonical.sort(key=lambda item: item["item_id"])
    return digest(canonical)


def ordered_manifest_digest(items: Iterable[Mapping[str, Any]]) -> tuple[int, str]:
    """Hash the existing manifest bytes with only one ordered record in memory."""
    hasher = hashlib.sha256(b"[")
    count = 0
    for item in items:
        if count:
            hasher.update(b",")
        hasher.update(canonical_json(item_record(str(item["item_id"]), item["payload"])).encode())
        count += 1
    hasher.update(b"]")
    return count, "sha256:" + hasher.hexdigest()


def _scope(connection: Connection, tenant: str, source: str, scope_id: str) -> RowMapping:
    row = (
        connection.execute(
            text("""SELECT * FROM platform.ownership_scope WHERE tenant_id=:tenant
        AND source_id=:source AND scope_id=:scope FOR UPDATE"""),
            {"tenant": tenant, "source": source, "scope": scope_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None or not row["lifecycle_allowed"]:
        raise AcceptanceError(403, "AUTHORIZATION_FAILED", "Snapshot authority required.")
    return row


def _status(connection: Connection, row: RowMapping, duplicate: bool = False) -> SnapshotStatus:
    chunks = (
        connection.execute(
            text("""SELECT chunk_number,item_count,content_hash,accepted_at
        FROM platform.snapshot_chunk WHERE placement_bucket=:placement_bucket
          AND tenant_id=:tenant_id AND source_id=:source_id AND snapshot_id=:snapshot_id
        ORDER BY chunk_number"""),
            dict(row),
        )
        .mappings()
        .all()
    )
    return SnapshotStatus(
        **{
            key: row[key]
            for key in (
                "snapshot_id",
                "source_id",
                "scope_id",
                "authority_generation",
                "scope_epoch",
                "expected_mutation_revision",
                "status",
                "expected_chunk_count",
                "expected_item_count",
                "manifest_hash",
                "failure_reason",
                "created_at",
                "completed_at",
            )
        },
        duplicate=duplicate,
        received_chunk_count=len(chunks),
        received_item_count=sum(chunk["item_count"] for chunk in chunks),
        chunks=[ChunkStatus.model_validate(chunk) for chunk in chunks],
    )


def create(engine: Engine, claims: Claims, request: SnapshotCreate) -> SnapshotStatus:
    request_hash = digest(request.model_dump(mode="json"))
    with authenticated_transaction(engine, claims) as (connection, context):
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.snapshot WHERE tenant_id=:tenant
                AND source_id=:source AND snapshot_id=:snapshot FOR UPDATE"""),
                {
                    "tenant": context.tenant_id,
                    "source": context.source_id,
                    "snapshot": request.snapshot_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if existing["create_hash"] != request_hash:
                raise AcceptanceError(
                    409, "IDEMPOTENCY_CONFLICT", "Snapshot identity has different metadata."
                )
            return _status(connection, existing, True)
        scope = _scope(connection, context.tenant_id, context.source_id, request.scope_id)
        if request.authority_generation != scope["authority_generation"]:
            raise AcceptanceError(
                403, "AUTHORIZATION_FAILED", "Authority generation is not current."
            )
        if request.scope_epoch != scope["scope_epoch"]:
            raise AcceptanceError(409, "SCOPE_FENCE_CONFLICT", "Scope epoch is not current.")
        if request.expected_mutation_revision != scope["mutation_revision"]:
            raise AcceptanceError(
                409,
                "SNAPSHOT_FENCE_CONFLICT",
                "Scope mutation revision changed; refresh and rebuild the snapshot.",
                details={
                    "expected_mutation_revision": request.expected_mutation_revision,
                    "current_mutation_revision": scope["mutation_revision"],
                },
            )
        placement = connection.execute(
            text("SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:tenant"),
            {"tenant": context.tenant_id},
        ).scalar_one()
        params = {
            "bucket": placement,
            "tenant": context.tenant_id,
            "source": context.source_id,
            "snapshot": request.snapshot_id,
            "scope": request.scope_id,
            "authority": request.authority_generation,
            "epoch": request.scope_epoch,
            "mutation_revision": request.expected_mutation_revision,
            "hash": request_hash,
        }
        row = (
            connection.execute(
                text("""INSERT INTO platform.snapshot
            (placement_bucket,tenant_id,source_id,snapshot_id,scope_id,authority_generation,
             scope_epoch,expected_mutation_revision,create_hash)
             VALUES (:bucket,:tenant,:source,:snapshot,:scope,
             :authority,:epoch,:mutation_revision,:hash) RETURNING *"""),
                params,
            )
            .mappings()
            .one()
        )
        return _status(connection, row)


def upload_chunk(
    engine: Engine, claims: Claims, snapshot_id: str, chunk_number: int, chunk: SnapshotChunk
) -> tuple[SnapshotStatus, bool]:
    normalized = sorted(
        [item_record(item.item_id, item.payload.model_dump(mode="json")) for item in chunk.items],
        key=lambda item: item["item_id"],
    )
    chunk_hash = digest(normalized)
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT * FROM platform.snapshot WHERE tenant_id=:tenant AND source_id=:source
            AND snapshot_id=:snapshot FOR UPDATE"""),
                {"tenant": context.tenant_id, "source": context.source_id, "snapshot": snapshot_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Snapshot not found.")
        existing = connection.execute(
            text("""SELECT content_hash FROM platform.snapshot_chunk WHERE tenant_id=:tenant
            AND source_id=:source AND snapshot_id=:snapshot AND chunk_number=:chunk"""),
            {
                "tenant": context.tenant_id,
                "source": context.source_id,
                "snapshot": snapshot_id,
                "chunk": chunk_number,
            },
        ).scalar_one_or_none()
        if existing is not None:
            if existing != chunk_hash:
                raise AcceptanceError(
                    409, "IDEMPOTENCY_CONFLICT", "Chunk identity has different content."
                )
            return _status(connection, row, True), True
        if row["status"] != "receiving":
            raise AcceptanceError(409, "SNAPSHOT_IMMUTABLE", "Completed snapshot is immutable.")
        scope = _scope(connection, context.tenant_id, context.source_id, row["scope_id"])
        if row["authority_generation"] != scope["authority_generation"]:
            raise AcceptanceError(409, "AUTHORITY_FENCE_CONFLICT", "Snapshot authority is stale.")
        if row["scope_epoch"] != scope["scope_epoch"]:
            raise AcceptanceError(409, "SCOPE_FENCE_CONFLICT", "Snapshot scope is stale.")
        duplicate = connection.execute(
            text("""SELECT item_id FROM platform.snapshot_item WHERE tenant_id=:tenant
            AND source_id=:source AND snapshot_id=:snapshot AND item_id=ANY(:items) LIMIT 1"""),
            {
                "tenant": context.tenant_id,
                "source": context.source_id,
                "snapshot": snapshot_id,
                "items": [item["item_id"] for item in normalized],
            },
        ).scalar_one_or_none()
        if duplicate is not None:
            raise AcceptanceError(409, "DUPLICATE_SNAPSHOT_ITEM", "Item occurs in multiple chunks.")
        params = dict(row)
        params.update(chunk=chunk_number, hash=chunk_hash, count=len(normalized))
        connection.execute(
            text("""INSERT INTO platform.snapshot_chunk
            (placement_bucket,tenant_id,source_id,snapshot_id,chunk_number,content_hash,item_count)
            VALUES (:placement_bucket,:tenant_id,:source_id,:snapshot_id,:chunk,:hash,:count)"""),
            params,
        )
        for item in normalized:
            connection.execute(
                text("""INSERT INTO platform.snapshot_item
                (placement_bucket,tenant_id,source_id,snapshot_id,chunk_number,item_id,payload,item_hash)
                VALUES (:placement_bucket,:tenant_id,:source_id,:snapshot_id,:chunk,:item,
                  CAST(:payload AS jsonb),:item_hash)"""),
                {
                    **params,
                    "item": item["item_id"],
                    "payload": canonical_json(item["payload"]),
                    "item_hash": digest(item),
                },
            )
        current = (
            connection.execute(
                text(
                    "SELECT * FROM platform.snapshot WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id AND source_id=:source_id AND snapshot_id=:snapshot_id"
                ),
                params,
            )
            .mappings()
            .one()
        )
        return _status(connection, current), False


def complete(
    engine: Engine, claims: Claims, snapshot_id: str, manifest: SnapshotComplete
) -> SnapshotStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT * FROM platform.snapshot WHERE tenant_id=:tenant AND source_id=:source
            AND snapshot_id=:snapshot FOR UPDATE"""),
                {"tenant": context.tenant_id, "source": context.source_id, "snapshot": snapshot_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Snapshot not found.")
        if row["status"] == "ready":
            if any(
                (
                    row["expected_chunk_count"] != manifest.expected_chunk_count,
                    row["expected_item_count"] != manifest.expected_item_count,
                    row["manifest_hash"] != manifest.manifest_hash,
                )
            ):
                raise AcceptanceError(409, "IDEMPOTENCY_CONFLICT", "Completion manifest differs.")
            return _status(connection, row, True)
        scope = _scope(connection, context.tenant_id, context.source_id, row["scope_id"])
        if row["authority_generation"] != scope["authority_generation"]:
            raise AcceptanceError(409, "AUTHORITY_FENCE_CONFLICT", "Snapshot authority is stale.")
        if row["scope_epoch"] != scope["scope_epoch"]:
            raise AcceptanceError(409, "SCOPE_FENCE_CONFLICT", "Snapshot scope is stale.")
        params = {"tenant": context.tenant_id, "source": context.source_id, "snapshot": snapshot_id}
        chunks, first, last = connection.execute(
            text("""SELECT count(*),min(chunk_number),max(chunk_number)
            FROM platform.snapshot_chunk WHERE tenant_id=:tenant
            AND source_id=:source AND snapshot_id=:snapshot"""),
            params,
        ).one()
        # The snapshot/chunk primary key supplies uniqueness. These aggregates
        # therefore prove contiguity, including the canonical zero-chunk case.
        if chunks != manifest.expected_chunk_count or (
            chunks and (first != 0 or last != chunks - 1)
        ):
            raise AcceptanceError(
                409, "SNAPSHOT_INCOMPLETE", "Required chunk sequence is incomplete."
            )
        # A server-side cursor prevents the driver or Python from retaining the
        # whole catalog. C collation matches the public digest's exact ID order.
        with connection.execute(
            text("""SELECT item_id,payload FROM platform.snapshot_item WHERE tenant_id=:tenant
            AND source_id=:source AND snapshot_id=:snapshot ORDER BY item_id COLLATE "C"
            """),
            params,
            execution_options={"yield_per": 100},
        ) as records:
            item_count, manifest_hash = ordered_manifest_digest(
                dict(record) for record in records.mappings()
            )
        if item_count != manifest.expected_item_count:
            raise AcceptanceError(409, "SNAPSHOT_ITEM_COUNT_MISMATCH", "Item count does not match.")
        if manifest_hash != manifest.manifest_hash:
            raise AcceptanceError(
                409, "SNAPSHOT_DIGEST_MISMATCH", "Manifest digest does not match."
            )
        ready = (
            connection.execute(
                text("""UPDATE platform.snapshot SET status='ready',expected_chunk_count=:chunks,
            expected_item_count=:items,manifest_hash=:hash,completed_at=clock_timestamp()
            WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id
              AND source_id=:source_id AND snapshot_id=:snapshot_id AND status='receiving'
            RETURNING *"""),
                {
                    **dict(row),
                    "chunks": manifest.expected_chunk_count,
                    "items": manifest.expected_item_count,
                    "hash": manifest.manifest_hash,
                },
            )
            .mappings()
            .one()
        )
        return _status(connection, ready)


def read(engine: Engine, claims: Claims, snapshot_id: str) -> SnapshotStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT * FROM platform.snapshot WHERE tenant_id=:tenant AND source_id=:source
            AND snapshot_id=:snapshot"""),
                {"tenant": context.tenant_id, "source": context.source_id, "snapshot": snapshot_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Snapshot not found.")
        return _status(connection, row)
