"""Leased imports commit bounded canonical records and checkpoints together."""

import hashlib
import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Engine, text

from search_platform.canonical_acceptance.service import accept_item
from search_platform.catalog.service import accept as accept_catalog
from search_platform.contracts.acceptance import ItemMutation
from search_platform.contracts.bulk import BulkCreate, ObjectChunk
from search_platform.contracts.catalog import CatalogMutation
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json
from search_platform.infrastructure.tracing import workflow
from search_platform.ingestion.objects import ObjectStore
from search_platform.projection.store import LeaseLost
from search_platform.tenancy.authentication import Claims, authenticated_transaction

_ITEM_ADAPTER: TypeAdapter[ItemMutation] = TypeAdapter(ItemMutation)


def create(engine: Engine, claims: Claims, request: BulkCreate) -> dict[str, Any]:
    digest = hashlib.sha256(canonical_json(request.model_dump(mode="json")).encode()).hexdigest()
    with authenticated_transaction(engine, claims) as (connection, context):
        params = {
            "tenant": context.tenant_id,
            "source": context.source_id,
            "id": request.operation_id,
        }
        previous = (
            connection.execute(
                text(
                    "SELECT * FROM platform.bulk_operation WHERE tenant_id=:tenant AND source_id=:source AND operation_id=:id FOR UPDATE"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if previous:
            if previous["create_hash"] != digest:
                raise AcceptanceError(
                    409, "IDEMPOTENCY_CONFLICT", "Bulk operation metadata differs."
                )
            return {**dict(previous), "duplicate": True}
        row = (
            connection.execute(
                text("""INSERT INTO platform.bulk_operation
          (tenant_id,source_id,operation_id,principal_id,credential_version,create_hash,expected_chunks,expected_records)
          VALUES(:tenant,:source,:id,:principal,:credential,:hash,:chunks,:records) RETURNING *"""),
                {
                    **params,
                    "principal": claims.sub,
                    "credential": claims.credential_version,
                    "hash": digest,
                    "chunks": request.expected_chunks,
                    "records": request.expected_records,
                },
            )
            .mappings()
            .one()
        )
        return {**dict(row), "duplicate": False}


def register(
    engine: Engine, claims: Claims, operation: str, ordinal: int, request: ObjectChunk
) -> dict[str, Any]:
    with authenticated_transaction(engine, claims) as (connection, context):
        params = {
            "tenant": context.tenant_id,
            "source": context.source_id,
            "id": operation,
            "ordinal": ordinal,
        }
        job = (
            connection.execute(
                text(
                    "SELECT * FROM platform.bulk_operation WHERE tenant_id=:tenant AND source_id=:source AND operation_id=:id FOR UPDATE"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if job is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Bulk operation not found.")
        previous = (
            connection.execute(
                text(
                    "SELECT * FROM platform.bulk_chunk WHERE tenant_id=:tenant AND source_id=:source AND operation_id=:id AND ordinal=:ordinal"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if previous:
            if (previous["checksum"], previous["record_count"]) != (
                request.checksum,
                request.record_count,
            ):
                raise AcceptanceError(409, "IDEMPOTENCY_CONFLICT", "Bulk chunk differs.")
            return {**dict(previous), "duplicate": True}
        if job["state"] != "receiving" or ordinal >= job["expected_chunks"]:
            raise AcceptanceError(
                409, "BULK_IMMUTABLE", "Bulk manifest is sealed or ordinal is outside manifest."
            )
        obj = (
            connection.execute(
                text(
                    "SELECT * FROM platform.catalog_object WHERE tenant_id=:tenant AND source_id=:source AND object_id=:object"
                ),
                {**params, "object": request.object_id},
            )
            .mappings()
            .one_or_none()
        )
        if obj is None or obj["checksum"] != request.checksum:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Owned import object not found.")
        row = (
            connection.execute(
                text("""INSERT INTO platform.bulk_chunk(tenant_id,source_id,operation_id,ordinal,object_id,checksum,record_count)
          VALUES(:tenant,:source,:id,:ordinal,:object,:checksum,:count) RETURNING *"""),
                {
                    **params,
                    "object": request.object_id,
                    "checksum": request.checksum,
                    "count": request.record_count,
                },
            )
            .mappings()
            .one()
        )
        return {**dict(row), "duplicate": False}


def records(store: ObjectStore, chunk: Any) -> list[dict[str, Any]]:
    data = store.get(chunk["tenant_id"], chunk["source_id"], chunk["checksum"], chunk["byte_count"])
    try:
        lines = data.decode("utf-8").splitlines()
        if len(lines) != chunk["record_count"]:
            raise ValueError("Record count mismatch")
        values = [json.loads(line) for line in lines]
        if any(not isinstance(v, dict) for v in values):
            raise ValueError("Object record required")
        return values
    except (ValueError, UnicodeError) as exc:
        raise AcceptanceError(
            400, "IMPORT_FORMAT_INVALID", "Expected bounded UTF-8 NDJSON mutation records."
        ) from exc


def transition(
    engine: Engine, claims: Claims, operation: str, action: str, store: ObjectStore
) -> dict[str, Any]:
    with authenticated_transaction(engine, claims) as (connection, context):
        params = {"tenant": context.tenant_id, "source": context.source_id, "id": operation}
        job = (
            connection.execute(
                text(
                    "SELECT * FROM platform.bulk_operation WHERE tenant_id=:tenant AND source_id=:source AND operation_id=:id"
                    + ("" if action == "status" else " FOR UPDATE")
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if job is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Bulk operation not found.")
        state = job["state"]
        if action == "validate" and state == "receiving":
            summary = connection.execute(
                text(
                    "SELECT count(*),sum(record_count),min(ordinal),max(ordinal) FROM platform.bulk_chunk WHERE tenant_id=:tenant AND source_id=:source AND operation_id=:id"
                ),
                params,
            ).one()
            if (
                summary[0] != job["expected_chunks"]
                or (summary[1] or 0) != job["expected_records"]
                or (summary[0] and (summary[2] != 0 or summary[3] != summary[0] - 1))
            ):
                raise AcceptanceError(
                    409, "BULK_INCOMPLETE", "Complete contiguous chunk manifest required."
                )
            # Validation reads one bounded object at a time; no mutation authority.
            for chunk in connection.execute(
                text("""SELECT c.*,o.byte_count FROM platform.bulk_chunk c JOIN platform.catalog_object o
              USING(tenant_id,source_id,object_id) WHERE c.tenant_id=:tenant AND c.source_id=:source AND c.operation_id=:id ORDER BY ordinal"""),
                params,
            ).mappings():
                records(store, chunk)
            state = "validated"
        elif action == "commit" and state == "validated":
            state = "pending"
        elif action == "abort" and state != "completed":
            state = "aborted"
        elif action not in ("status", "validate", "commit", "abort") or (
            action == "commit" and state == "receiving"
        ):
            raise AcceptanceError(
                409, "BULK_STATE_CONFLICT", "Bulk operation transition is unavailable."
            )
        if action == "status":
            return dict(job)
        connection.execute(
            text(
                "UPDATE platform.bulk_operation SET state=:state,token=CASE WHEN :state='processing' THEN token ELSE NULL END,lease_until=CASE WHEN :state='processing' THEN lease_until ELSE NULL END WHERE tenant_id=:tenant AND source_id=:source AND operation_id=:id"
            ),
            {**params, "state": state},
        )
        return {**dict(job), "state": state}


def claim(engine: Engine, claims: Claims, lease_seconds: int = 30) -> dict[str, Any] | None:
    if not 1 <= lease_seconds <= 300:
        raise ValueError("Invalid lease")
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""WITH candidate AS(SELECT operation_id FROM platform.bulk_operation WHERE tenant_id=:tenant AND source_id=:source
          AND principal_id=:principal AND credential_version=:credential
          AND (state='pending' OR (state='processing' AND lease_until<=clock_timestamp()))
          ORDER BY operation_id FOR UPDATE SKIP LOCKED LIMIT 1)
          UPDATE platform.bulk_operation b SET state='processing',token=:token,lease_until=clock_timestamp()+:lease*interval '1 second',attempts=attempts+1
          FROM candidate c WHERE b.tenant_id=:tenant AND b.source_id=:source AND b.operation_id=c.operation_id RETURNING b.*"""),
                {
                    "tenant": context.tenant_id,
                    "source": context.source_id,
                    "principal": claims.sub,
                    "credential": claims.credential_version,
                    "token": uuid4(),
                    "lease": lease_seconds,
                },
            )
            .mappings()
            .one_or_none()
        )
        return dict(row) if row else None


@workflow("ingestion.bulk")
def process(
    engine: Engine,
    claims: Claims,
    store: ObjectStore,
    work: dict[str, Any],
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> str:
    # Tenant lifecycle, scope, then operation, matching ordinary canonical mutations. The
    # canonical commit and checkpoint share this transaction and lease fence.
    with authenticated_transaction(engine, claims) as (connection, context):
        from search_platform.indexing.store import lock_tenant

        lock_tenant(connection, context.tenant_id)
        connection.execute(
            text(
                "SELECT scope_id FROM platform.ownership_scope WHERE tenant_id=:tenant AND source_id=:source FOR UPDATE"
            ),
            {"tenant": context.tenant_id, "source": context.source_id},
        )
        current = (
            connection.execute(
                text("""SELECT * FROM platform.bulk_operation WHERE tenant_id=:tenant_id AND source_id=:source_id AND operation_id=:operation_id
          AND state='processing' AND token=:token AND lease_until>clock_timestamp() FOR UPDATE"""),
                work,
            )
            .mappings()
            .one_or_none()
        )
        if current is None:
            raise LeaseLost()
        chunk = (
            connection.execute(
                text("""SELECT c.*,o.byte_count FROM platform.bulk_chunk c JOIN platform.catalog_object o USING(tenant_id,source_id,object_id)
          WHERE c.tenant_id=:tenant_id AND c.source_id=:source_id AND c.operation_id=:operation_id AND ordinal=:cursor_chunk"""),
                dict(current),
            )
            .mappings()
            .one_or_none()
        )
        accepted = rejected = 0
        if chunk is not None:
            values = records(store, chunk)
            for offset, value in enumerate(values):
                if offset < current["cursor_record"]:
                    continue
                try:
                    with connection.begin_nested():
                        if "entity_type" in value:
                            result = accept_catalog(
                                connection, claims, CatalogMutation.model_validate(value)
                            )
                        else:
                            result = accept_item(
                                connection,
                                claims,
                                _ITEM_ADAPTER.validate_python(value),
                                "bulk:" + work["operation_id"],
                            ).model_dump(mode="json")
                    outcome = {
                        "status": "duplicate" if result["duplicate"] else "accepted",
                        "result": result,
                    }
                    accepted += 1
                except ValidationError:
                    outcome = {"status": "rejected", "code": "SCHEMA_VALIDATION_FAILED"}
                    rejected += 1
                except AcceptanceError as exc:
                    if exc.error.retryable or exc.status >= 500:
                        raise
                    outcome = {
                        "status": "conflicted" if exc.status == 409 else "rejected",
                        "code": exc.error.code,
                    }
                    rejected += 1
                connection.execute(
                    text("""INSERT INTO platform.bulk_outcome(tenant_id,source_id,operation_id,ordinal,record_offset,outcome)
                  VALUES(:tenant_id,:source_id,:operation_id,:ordinal,:offset,CAST(:outcome AS jsonb))"""),
                    {
                        **work,
                        "ordinal": chunk["ordinal"],
                        "offset": offset,
                        "outcome": canonical_json(outcome),
                    },
                )
                if checkpoint:
                    checkpoint("bulk_record")
        state = (
            "completed"
            if chunk is None or current["cursor_chunk"] + 1 >= current["expected_chunks"]
            else "pending"
        )
        changed = connection.execute(
            text("""UPDATE platform.bulk_operation SET state=:state,cursor_chunk=cursor_chunk+:advance,cursor_record=0,
          accepted=accepted+:accepted,rejected=rejected+:rejected,token=NULL,lease_until=NULL
          WHERE tenant_id=:tenant_id AND source_id=:source_id AND operation_id=:operation_id
          AND token=:token AND lease_until>clock_timestamp() RETURNING state"""),
            {
                **work,
                "state": state,
                "advance": int(chunk is not None),
                "accepted": accepted,
                "rejected": rejected,
            },
        ).scalar_one_or_none()
        if changed is None:
            raise LeaseLost()
        if checkpoint:
            checkpoint("before_bulk_checkpoint")
    if checkpoint:
        checkpoint("after_bulk_checkpoint")
    return str(changed)


def outcomes(
    engine: Engine, claims: Claims, operation: str, after: int, limit: int
) -> dict[str, Any]:
    with authenticated_transaction(engine, claims) as (connection, context):
        params = {
            "tenant": context.tenant_id,
            "source": context.source_id,
            "id": operation,
            "after": after,
            "limit": limit + 1,
        }
        if (
            connection.execute(
                text(
                    "SELECT 1 FROM platform.bulk_operation WHERE tenant_id=:tenant AND source_id=:source AND operation_id=:id"
                ),
                params,
            ).scalar_one_or_none()
            is None
        ):
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Bulk operation not found.")
        rows = [
            dict(row)
            for row in connection.execute(
                text("""SELECT ordinal,record_offset,outcome FROM platform.bulk_outcome
          WHERE tenant_id=:tenant AND source_id=:source AND operation_id=:id AND ordinal*100+record_offset>:after
          ORDER BY ordinal,record_offset LIMIT :limit"""),
                params,
            ).mappings()
        ]
        more = len(rows) > limit
        rows = rows[:limit]
        return {
            "outcomes": rows,
            "next_after": rows[-1]["ordinal"] * 100 + rows[-1]["record_offset"] if more else None,
        }
