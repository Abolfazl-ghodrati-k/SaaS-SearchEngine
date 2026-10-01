"""Leased canonical-driven baseline rebuilds for one concrete generation."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.configuration import compiled_index_construction
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_rebuild import (
    GenerationRebuildStatus,
    PlanGenerationRebuildStatus,
)
from search_platform.indexing.compiled_index import construction_body, contract_digest
from search_platform.indexing.document import canonical_json
from search_platform.indexing.observability import record_batch, record_outcome
from search_platform.indexing.store import lock_tenant
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.reconciliation.store import request_items
from search_platform.tenancy.authentication import Claims, authenticated_transaction

OWNED = """r.placement_bucket=:placement_bucket AND r.tenant_id=:tenant_id
  AND r.generation_id=:generation_id AND r.status='rebuilding'
  AND r.lease_token=:lease_token AND r.lease_until>clock_timestamp()"""


def _status(row: RowMapping, duplicate: bool = False) -> GenerationRebuildStatus:
    fields = GenerationRebuildStatus.model_fields.keys() - {"duplicate"}
    value = {field: row[field] for field in fields}
    value["generation_id"] = str(value["generation_id"])
    return GenerationRebuildStatus(**value, duplicate=duplicate)


def _plan_status(
    row: RowMapping | dict[str, Any], duplicate: bool = False
) -> PlanGenerationRebuildStatus:
    return PlanGenerationRebuildStatus(
        tenant_id=row["tenant_id"],
        generation_id=str(row["generation_id"]),
        generation_plan_id=row["generation_plan_id"],
        physical_index=row["physical_index"],
        generation_version=row["generation_version"],
        generation_epoch=row["generation_epoch"],
        schema_version=row["schema_version"],
        index_contract_digest=row["index_contract_digest"],
        baseline_digest=row["baseline_digest"],
        baseline_item_upper_bound=row["baseline_item_upper_bound"],
        boundary=row["boundary"],
        status=row["status"],
        phase=row["phase"],
        cursor_item_id=row["cursor_item_id"],
        batch_size=row["batch_size"],
        processed_count=row["processed_count"],
        enqueued_count=row["enqueued_count"],
        populated_count=row["populated_count"],
        attempts=row["attempts"],
        last_error_code=row["last_error_code"],
        requested_principal_id=row["requested_principal_id"],
        requested_source_id=row["requested_by_source_id"],
        requested_request_id=row["requested_request_id"],
        requested_at=row["requested_at"],
        started_at=row["started_at"],
        index_verified_at=row["index_verified_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
        duplicate=duplicate,
    )


def _baseline_digest(boundary: list[dict[str, Any]], upper: str) -> str:
    payload = {"boundary": boundary, "item_upper_bound": upper}
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode()).hexdigest()


def _verify_plan_rebuild(
    connection: Connection,
    generation: RowMapping | dict[str, Any],
    row: RowMapping | dict[str, Any],
) -> None:
    pairs = (
        ("generation_id", "generation_id"),
        ("generation_plan_id", "generation_plan_id"),
        ("physical_index", "physical_index"),
        ("generation_version", "version"),
        ("generation_epoch", "epoch"),
        ("schema_version", "schema_version"),
    )
    if any(row[left] != generation[right] for left, right in pairs):
        raise AcceptanceError(
            500,
            "GENERATION_REBUILD_INTEGRITY_FAILURE",
            "Stored generation rebuild provenance integrity failed.",
        )
    boundary = row["boundary"]
    if not isinstance(boundary, list) or row["baseline_digest"] != _baseline_digest(
        boundary, str(row["baseline_item_upper_bound"])
    ):
        raise AcceptanceError(
            500,
            "GENERATION_REBUILD_INTEGRITY_FAILURE",
            "Stored generation rebuild baseline integrity failed.",
        )
    artifact = compiled_index_construction._load_artifact(connection, generation)
    if row["index_contract_digest"] != contract_digest(artifact):
        raise AcceptanceError(
            500,
            "GENERATION_REBUILD_INTEGRITY_FAILURE",
            "Stored generation rebuild index contract integrity failed.",
        )


def _require_controller(
    connection: Connection, tenant: str, source: str, *, lock: bool = False
) -> None:
    suffix = " FOR UPDATE" if lock else ""
    allowed = connection.execute(
        text(
            "SELECT 1 FROM platform.ownership_scope WHERE tenant_id=:tenant "
            "AND source_id=:source AND lifecycle_allowed" + suffix
        ),
        {"tenant": tenant, "source": source},
    ).scalar_one_or_none()
    if allowed is None:
        raise AcceptanceError(
            403,
            "GENERATION_CONTROL_FORBIDDEN",
            "The source does not own the lifecycle-authoritative item scope.",
        )


def request(engine: Engine, claims: Claims, generation: UUID) -> GenerationRebuildStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        # Shared lock order: tenant advisory lock, tenant, scopes, generation, rebuild.
        lock_tenant(connection, context.tenant_id)
        _require_controller(connection, context.tenant_id, context.source_id, lock=True)
        boundary_rows = (
            connection.execute(
                text("SELECT * FROM platform.capture_generation_rebuild_boundary(:tenant,:source)"),
                {"tenant": context.tenant_id, "source": context.source_id},
            )
            .mappings()
            .all()
        )
        if not boundary_rows:
            raise AcceptanceError(
                403, "GENERATION_CONTROL_FORBIDDEN", "No authoritative tenant scope exists."
            )
        target = (
            connection.execute(
                text("""SELECT * FROM platform.search_generation WHERE tenant_id=:tenant
                  AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if target is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation not found.")
        if target["generation_plan_id"] is not None:
            raise AcceptanceError(
                409,
                "PLAN_BOUND_REBUILD_REQUIRED",
                "Plan-bound generations must use their generation-plan rebuild resource.",
            )
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.generation_rebuild WHERE tenant_id=:tenant
                  AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            return _status(existing, True)
        if target["state"] != "building" or target["schema_version"] != "title-index-v1":
            raise AcceptanceError(
                409, "GENERATION_NOT_REBUILDABLE", "Generation is not a new building target."
            )
        boundary = [dict(row) for row in boundary_rows]
        connection.execute(
            text("""INSERT INTO platform.generation_rebuild
              (placement_bucket,tenant_id,generation_id,generation_epoch,schema_version,
               placement_epoch,requested_by_source_id,boundary)
              VALUES (:bucket,:tenant,:generation,:epoch,:schema,:placement_epoch,:source,
                CAST(:boundary AS jsonb))"""),
            {
                "bucket": target["placement_bucket"],
                "tenant": context.tenant_id,
                "generation": generation,
                "epoch": target["epoch"],
                "schema": target["schema_version"],
                "placement_epoch": boundary_rows[0]["placement_epoch"],
                "source": context.source_id,
                "boundary": json.dumps(boundary),
            },
        )
        created = (
            connection.execute(
                text("""SELECT * FROM platform.generation_rebuild WHERE tenant_id=:tenant
                  AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one()
        )
        return _status(created)


def request_plan(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
    request_id: str,
) -> PlanGenerationRebuildStatus:
    """Capture one immutable canonical high-water boundary for one exact generation."""
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        generation = compiled_index_construction._generation_for_plan(
            connection, context.tenant_id, registry_id, activation_id, plan_id
        )
        _require_controller(connection, context.tenant_id, context.source_id, lock=True)
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.generation_rebuild
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation["generation_id"]},
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if existing["generation_plan_id"] is None:
                raise AcceptanceError(
                    409,
                    "GENERATION_REBUILD_CONFLICT",
                    "A conflicting legacy rebuild already exists for the generation.",
                )
            _verify_plan_rebuild(connection, generation, existing)
            return _plan_status(existing, True)

        construction = (
            connection.execute(
                text("""SELECT * FROM platform.generation_index_construction
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation["generation_id"]},
            )
            .mappings()
            .one_or_none()
        )
        if (
            generation["state"] != "building"
            or generation["version"] != 2
            or generation["epoch"] != 1
            or generation["seed_cursor"] is not None
            or generation["seeding_complete"]
            or construction is None
            or construction["status"] != "completed"
            or construction["verified_at"] is None
            or construction["completed_at"] is None
        ):
            raise AcceptanceError(
                409,
                "GENERATION_NOT_REBUILDABLE",
                "Generation does not have completed compiled-index construction evidence.",
            )
        compiled_index_construction._verify_plan_binding(connection, generation)
        artifact = compiled_index_construction._load_artifact(connection, generation)
        digest = contract_digest(artifact)
        if (
            construction["generation_plan_id"] != generation["generation_plan_id"]
            or construction["physical_index"] != generation["physical_index"]
            or construction["index_contract_digest"] != digest
        ):
            raise AcceptanceError(
                500,
                "GENERATION_REBUILD_PROVENANCE_FAILURE",
                "Compiled-index construction provenance integrity failed.",
            )
        boundary_rows = list(
            connection.execute(
                text("SELECT * FROM platform.capture_generation_rebuild_boundary(:tenant,:source)"),
                {"tenant": context.tenant_id, "source": context.source_id},
            ).mappings()
        )
        if not boundary_rows:
            raise AcceptanceError(
                403, "GENERATION_CONTROL_FORBIDDEN", "No authoritative tenant scope exists."
            )
        boundary = [dict(row) for row in boundary_rows]
        upper = connection.execute(
            text("""SELECT COALESCE(max(item_id),'') FROM platform.canonical_item
              WHERE placement_bucket=:bucket AND tenant_id=:tenant"""),
            {"bucket": generation["placement_bucket"], "tenant": context.tenant_id},
        ).scalar_one()
        row = (
            connection.execute(
                text("""INSERT INTO platform.generation_rebuild
                  (placement_bucket,tenant_id,generation_id,generation_epoch,schema_version,
                   placement_epoch,requested_by_source_id,boundary,generation_plan_id,
                   physical_index,generation_version,index_contract_digest,baseline_digest,
                   baseline_item_upper_bound,requested_principal_id,requested_request_id)
                  VALUES (:bucket,:tenant,:generation,:epoch,:schema,:placement_epoch,:source,
                    CAST(:boundary AS jsonb),:plan,:physical,:version,:contract,:baseline,
                    :upper,:principal,:request) RETURNING *"""),
                {
                    "bucket": generation["placement_bucket"],
                    "tenant": context.tenant_id,
                    "generation": generation["generation_id"],
                    "epoch": generation["epoch"],
                    "schema": generation["schema_version"],
                    "placement_epoch": boundary_rows[0]["placement_epoch"],
                    "source": context.source_id,
                    "boundary": json.dumps(boundary),
                    "plan": plan_id,
                    "physical": generation["physical_index"],
                    "version": generation["version"],
                    "contract": digest,
                    "baseline": _baseline_digest(boundary, str(upper)),
                    "upper": upper,
                    "principal": claims.sub,
                    "request": request_id,
                },
            )
            .mappings()
            .one()
        )
        return _plan_status(row)


def read(engine: Engine, claims: Claims, generation: UUID) -> GenerationRebuildStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        _require_controller(connection, context.tenant_id, context.source_id)
        row = (
            connection.execute(
                text("""SELECT * FROM platform.generation_rebuild WHERE tenant_id=:tenant
                  AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation rebuild not found.")
        return _status(row)


def read_plan(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
) -> PlanGenerationRebuildStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        generation = compiled_index_construction._generation_for_plan(
            connection, context.tenant_id, registry_id, activation_id, plan_id
        )
        _require_controller(connection, context.tenant_id, context.source_id)
        row = (
            connection.execute(
                text("""SELECT * FROM platform.generation_rebuild
                  WHERE tenant_id=:tenant AND generation_id=:generation
                    AND generation_plan_id=:plan"""),
                {
                    "tenant": context.tenant_id,
                    "generation": generation["generation_id"],
                    "plan": plan_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(
                404, "GENERATION_REBUILD_NOT_FOUND", "Generation rebuild was not found."
            )
        _verify_plan_rebuild(connection, generation, row)
        return _plan_status(row)


def claim(engine: Engine, tenant: str, worker: str, lease: int = 30) -> dict[str, Any] | None:
    if not 1 <= lease <= 300:
        raise ValueError("Invalid lease duration")
    token = uuid4()
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
          SELECT placement_bucket,tenant_id,generation_id FROM platform.generation_rebuild
          WHERE tenant_id=:tenant AND ((status IN ('pending','retry_wait')
            AND next_attempt_at<=clock_timestamp())
            OR (status='rebuilding' AND lease_until<=clock_timestamp()))
          ORDER BY next_attempt_at,requested_at,generation_id FOR UPDATE SKIP LOCKED LIMIT 1)
          UPDATE platform.generation_rebuild r SET status='rebuilding',worker_id=:worker,
            lease_token=:token,lease_until=clock_timestamp()+:lease*interval '1 second',
            attempts=r.attempts+1,started_at=COALESCE(started_at,clock_timestamp()),
            updated_at=clock_timestamp()
          FROM candidate c WHERE (r.placement_bucket,r.tenant_id,r.generation_id)=
            (c.placement_bucket,c.tenant_id,c.generation_id) RETURNING r.*"""),
                {"tenant": tenant, "worker": worker, "token": token, "lease": lease},
            )
            .mappings()
            .one_or_none()
        )
    return None if row is None else dict(row)


def _boundary_error(job: RowMapping, scopes: list[RowMapping]) -> str | None:
    boundary = job["boundary"]
    if not isinstance(boundary, list):
        return "BOUNDARY_FORMAT_INVALID"
    captured = {
        (entry.get("source_id"), entry.get("scope_id")): (
            entry.get("authority_generation"),
            entry.get("scope_epoch"),
            entry.get("placement_epoch"),
        )
        for entry in boundary
        if isinstance(entry, dict)
    }
    current = {
        (row["source_id"], row["scope_id"]): (
            row["authority_generation"],
            row["scope_epoch"],
            job["placement_epoch"],
        )
        for row in scopes
    }
    if not scopes:
        return "AUTHORITY_SCOPE_MISSING"
    controller_present = any(
        row["source_id"] == job["requested_by_source_id"] and row["lifecycle_allowed"]
        for row in scopes
    )
    # mutation_revision is intentionally excluded: it identifies future catch-up rescans.
    if not controller_present:
        return "CONTROLLER_AUTHORITY_LOST"
    if captured.keys() != current.keys():
        return "AUTHORITY_SCOPE_SET_CHANGED"
    if captured != current:
        return "AUTHORITY_FENCE_CHANGED"
    return None


def _close(
    connection: Connection, work: dict[str, Any], status: str, code: str | None = None
) -> str:
    changed = connection.execute(
        text(
            """UPDATE platform.generation_rebuild r SET status=:status,phase='done',
          last_error_code=:code,completed_at=clock_timestamp(),updated_at=clock_timestamp(),
          populated_count=(SELECT count(*) FROM platform.generation_rebuild_item i
            WHERE (i.placement_bucket,i.tenant_id,i.generation_id)=
              (r.placement_bucket,r.tenant_id,r.generation_id)),
          worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE """
            + OWNED
            + " RETURNING status"
        ),
        {**work, "status": status, "code": None if code is None else code[:64]},
    ).scalar_one_or_none()
    if changed is None:
        raise LeaseLost()
    return str(changed)


def _release(
    connection: Connection,
    work: dict[str, Any],
    *,
    status: str,
    phase: str,
    code: str | None = None,
    delay: int = 0,
) -> str:
    changed = connection.execute(
        text(
            """UPDATE platform.generation_rebuild r SET status=:status,phase=:phase,
          last_error_code=:code,next_attempt_at=clock_timestamp()+:delay*interval '1 second',
          updated_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE """
            + OWNED
            + " RETURNING status"
        ),
        {
            **work,
            "status": status,
            "phase": phase,
            "code": None if code is None else code[:64],
            "delay": delay,
        },
    ).scalar_one_or_none()
    if changed is None:
        raise LeaseLost()
    return str(changed)


def retry(engine: Engine, work: dict[str, Any], code: str, *, terminal: bool = False) -> bool:
    """Record a redacted deterministic failure or a bounded transient retry."""
    with worker_transaction(engine, work["tenant_id"]) as connection:
        if terminal:
            _close(connection, work, "failed", code)
        else:
            delay = min(300, 2 ** min(int(work["attempts"]), 8))
            _release(
                connection,
                work,
                status="retry_wait",
                phase=str(work["phase"]),
                code=code,
                delay=delay,
            )
    record_outcome("failed" if terminal else "retry_wait")
    return True


def _managed_index_contract(engine: Engine, work: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Re-prove Task 8 evidence and reconstruct the exact immutable index contract."""
    with worker_transaction(engine, work["tenant_id"]) as connection:
        owned = connection.execute(
            text("SELECT 1 FROM platform.generation_rebuild r WHERE " + OWNED), work
        ).scalar_one_or_none()
        generation = (
            connection.execute(
                text("""SELECT * FROM platform.search_generation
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
        if owned is None:
            raise LeaseLost()
        if generation is None or construction is None:
            raise AcceptanceError(
                500,
                "GENERATION_REBUILD_PROVENANCE_FAILURE",
                "Generation construction evidence is missing.",
            )
        _verify_plan_rebuild(connection, generation, work)
        if (
            generation["state"] != "building"
            or construction["status"] != "completed"
            or construction["verified_at"] is None
            or construction["completed_at"] is None
            or any(
                construction[field] != work[field]
                for field in (
                    "generation_id",
                    "generation_plan_id",
                    "physical_index",
                    "index_contract_digest",
                )
            )
        ):
            raise AcceptanceError(
                409,
                "GENERATION_REBUILD_FENCE_CHANGED",
                "Generation or compiled-index construction fence changed.",
            )
        compiled_index_construction._verify_plan_binding(connection, generation)
        artifact = compiled_index_construction._load_artifact(connection, generation)
        body = construction_body(
            artifact,
            compiled_index_construction._ownership(generation, str(work["index_contract_digest"])),
        )
        return str(work["physical_index"]), body


def _canonical_page(connection: Connection, job: RowMapping) -> list[RowMapping]:
    return list(
        connection.execute(
            text("""SELECT c.source_id,c.scope_id,c.item_id,c.incarnation,c.head_revision,
              c.domain_revision,c.lifecycle,c.projection_revision,
              m.projection_revision AS materialization_revision,m.incarnation AS materialization_incarnation,
              m.source_head_revision,m.source_domain_revision,m.schema_version AS materialization_schema,
              m.placement_epoch AS materialization_placement_epoch,m.document,m.content_hash,
              (m.item_id IS NOT NULL AND m.incarnation=c.incarnation
                AND m.source_head_revision=c.head_revision
                AND m.source_domain_revision=c.domain_revision
                AND m.projection_revision=c.projection_revision
                AND m.schema_version='item-title-v1'
                AND m.placement_epoch=:placement_epoch
                AND m.document->>'lifecycle'=c.lifecycle) AS materialization_current
              FROM platform.canonical_item c
              LEFT JOIN platform.item_materialization m
                USING (placement_bucket,tenant_id,item_id)
              WHERE c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
                AND c.item_id>:cursor
                AND (CAST(:generation_plan_id AS text) IS NULL OR
                  (c.item_id<=:baseline_item_upper_bound AND c.created_at<=:requested_at))
              ORDER BY c.item_id LIMIT :limit"""),
            {
                **dict(job),
                "cursor": job["cursor_item_id"],
                "limit": job["batch_size"],
            },
        ).mappings()
    )


def _enqueue_page(connection: Connection, work: dict[str, Any], job: RowMapping, upper: str) -> int:
    inserted = connection.execute(
        text("""WITH batch AS MATERIALIZED (
          SELECT c.placement_bucket,c.tenant_id,c.item_id,c.incarnation,c.head_revision,
            m.projection_revision,m.document,m.content_hash
          FROM platform.canonical_item c JOIN platform.item_materialization m
            USING (placement_bucket,tenant_id,item_id)
          WHERE c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
            AND c.item_id>:cursor AND c.item_id<=:upper
            AND (CAST(:generation_plan_id AS text) IS NULL OR
              (c.item_id<=:baseline_item_upper_bound AND c.created_at<=:requested_at))
            AND m.incarnation=c.incarnation AND m.source_head_revision=c.head_revision
            AND m.source_domain_revision=c.domain_revision
            AND m.projection_revision=c.projection_revision
            AND m.schema_version='item-title-v1' AND m.placement_epoch=:placement_epoch
            AND m.document->>'lifecycle'=c.lifecycle
        ), requirements AS (
          INSERT INTO platform.generation_rebuild_item
            (placement_bucket,tenant_id,generation_id,item_id,required_projection_revision,
             required_canonical_revision,required_incarnation,required_materialization_hash)
          SELECT placement_bucket,tenant_id,:generation_id,item_id,projection_revision,
            head_revision,incarnation,content_hash FROM batch
          ON CONFLICT (placement_bucket,tenant_id,generation_id,item_id) DO UPDATE SET
            required_projection_revision=excluded.required_projection_revision,
            required_canonical_revision=excluded.required_canonical_revision,
            required_incarnation=excluded.required_incarnation,
            required_materialization_hash=excluded.required_materialization_hash,
            recorded_at=clock_timestamp()
          WHERE platform.generation_rebuild_item.required_projection_revision
            < excluded.required_projection_revision RETURNING 1
        ), queued AS (
          INSERT INTO platform.index_work
            (placement_bucket,tenant_id,generation_id,item_id,projection_revision,generation_epoch,
             incarnation,canonical_revision,materialization,materialization_hash)
          SELECT placement_bucket,tenant_id,:generation_id,item_id,projection_revision,
            :generation_epoch,incarnation,head_revision,document,content_hash FROM batch
          ON CONFLICT DO NOTHING RETURNING 1
        ) SELECT (SELECT count(*) FROM queued),(SELECT count(*) FROM requirements)"""),
        {
            **work,
            "cursor": job["cursor_item_id"],
            "upper": upper,
            "placement_epoch": job["placement_epoch"],
            "generation_epoch": job["generation_epoch"],
        },
    ).one()
    return int(inserted[0])


def _scan(
    connection: Connection,
    work: dict[str, Any],
    job: RowMapping,
    checkpoint: Callable[[], None] | None,
) -> tuple[str, dict[str, list[str]], int, int]:
    rows = _canonical_page(connection, job)
    stale: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        if not row["materialization_current"]:
            stale[str(row["source_id"])].append(str(row["item_id"]))
    if stale:
        delay = min(300, 2 ** min(int(job["attempts"]), 8))
        result = _release(
            connection,
            work,
            status="retry_wait",
            phase="scan",
            code="MATERIALIZATION_NOT_CURRENT",
            delay=delay,
        )
        return result, stale, 0, 0
    upper = str(job["cursor_item_id"]) if not rows else str(rows[-1]["item_id"])
    actual_inserted = _enqueue_page(connection, work, job, upper) if rows else 0
    if checkpoint:
        checkpoint()
    complete = len(rows) < int(job["batch_size"])
    changed = connection.execute(
        text(
            """UPDATE platform.generation_rebuild r SET cursor_item_id=:cursor,
          processed_count=processed_count+:processed,enqueued_count=enqueued_count+:enqueued,
          status='pending',phase=:phase,next_attempt_at=clock_timestamp(),last_error_code=NULL,
          updated_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE """
            + OWNED
            + " RETURNING phase"
        ),
        {
            **work,
            "cursor": upper,
            "processed": len(rows),
            "enqueued": actual_inserted,
            "phase": "drain" if complete else "scan",
        },
    ).scalar_one_or_none()
    if changed is None:
        raise LeaseLost()
    return "pending", {}, len(rows), actual_inserted


def _drain(connection: Connection, work: dict[str, Any], job: RowMapping) -> str:
    unsatisfied = connection.execute(
        text("""SELECT b.item_id FROM platform.generation_rebuild_item b
          LEFT JOIN platform.index_progress p
            ON p.placement_bucket=b.placement_bucket AND p.tenant_id=b.tenant_id
            AND p.generation_id=b.generation_id AND p.item_id=b.item_id
          WHERE b.placement_bucket=:placement_bucket AND b.tenant_id=:tenant_id
            AND b.generation_id=:generation_id
            AND (p.item_id IS NULL OR p.projection_revision<b.required_projection_revision
              OR p.canonical_revision<b.required_canonical_revision)
          ORDER BY b.item_id LIMIT 1"""),
        work,
    ).scalar_one_or_none()
    if unsatisfied is None:
        return _close(connection, work, "rebuilt")
    terminal = connection.execute(
        text("""SELECT w.state FROM platform.generation_rebuild_item b
          JOIN LATERAL (SELECT state FROM platform.index_work w
            WHERE w.placement_bucket=b.placement_bucket AND w.tenant_id=b.tenant_id
              AND w.generation_id=b.generation_id AND w.item_id=b.item_id
              AND w.projection_revision>=b.required_projection_revision
            ORDER BY w.projection_revision DESC LIMIT 1) w ON true
          LEFT JOIN platform.index_progress p
            ON p.placement_bucket=b.placement_bucket AND p.tenant_id=b.tenant_id
            AND p.generation_id=b.generation_id AND p.item_id=b.item_id
          WHERE b.placement_bucket=:placement_bucket AND b.tenant_id=:tenant_id
            AND b.generation_id=:generation_id
            AND (p.item_id IS NULL OR p.projection_revision<b.required_projection_revision
              OR p.canonical_revision<b.required_canonical_revision)
            AND w.state IN ('quarantined','cancelled') LIMIT 1"""),
        work,
    ).scalar_one_or_none()
    if terminal is not None:
        return _close(connection, work, "failed", "BASELINE_INDEX_FAILED")
    return _release(connection, work, status="pending", phase=str(job["phase"]), delay=1)


def process(
    engine: Engine,
    work: dict[str, Any],
    checkpoint: Callable[[], None] | None = None,
    adapter: OpenSearch | None = None,
) -> str:
    managed = work.get("generation_plan_id") is not None
    if managed:
        if adapter is None:
            retry(engine, work, "REBUILD_INDEX_ADAPTER_REQUIRED")
            return "retry_wait"
        try:
            physical_index, expected = _managed_index_contract(engine, work)
            adapter.ready()
            adapter.verify_compiled(physical_index, expected, require_empty=False)
        except LeaseLost:
            raise
        except EngineFailure as exc:
            retry(engine, work, exc.code, terminal=exc.terminal)
            return "failed" if exc.terminal else "retry_wait"
        except AcceptanceError as exc:
            retry(engine, work, exc.error.code, terminal=True)
            return "failed"
        except Exception:
            retry(engine, work, "REBUILD_INDEX_VERIFICATION_FAILED")
            return "retry_wait"
    repairs: dict[str, list[str]] = {}
    processed = 0
    enqueued = 0
    with worker_transaction(engine, work["tenant_id"]) as connection:
        # The advisory lock also serializes materialization/index progress with this batch.
        lock_tenant(connection, work["tenant_id"])
        tenant_epoch = connection.execute(
            text("""SELECT placement_epoch FROM platform.tenant
              WHERE tenant_id=:tenant_id AND placement_bucket=:placement_bucket"""),
            work,
        ).scalar_one_or_none()
        scopes = list(
            connection.execute(
                text("""SELECT source_id,scope_id,authority_generation,scope_epoch,
                  lifecycle_allowed FROM platform.lock_generation_rebuild_boundary(:tenant_id)"""),
                work,
            ).mappings()
        )
        generation = (
            connection.execute(
                text("""SELECT * FROM platform.search_generation WHERE tenant_id=:tenant_id
                  AND placement_bucket=:placement_bucket AND generation_id=:generation_id FOR UPDATE"""),
                work,
            )
            .mappings()
            .one_or_none()
        )
        job = (
            connection.execute(
                text(
                    "SELECT r.* FROM platform.generation_rebuild r WHERE " + OWNED + " FOR UPDATE"
                ),
                work,
            )
            .mappings()
            .one_or_none()
        )
        if job is None:
            raise LeaseLost()
        fence_error = None
        if tenant_epoch != job["placement_epoch"]:
            fence_error = "PLACEMENT_FENCE_CHANGED"
        elif generation is None or generation["state"] != "building":
            fence_error = "GENERATION_STATE_CHANGED"
        elif generation["epoch"] != job["generation_epoch"]:
            fence_error = "GENERATION_EPOCH_CHANGED"
        elif generation["schema_version"] != job["schema_version"]:
            fence_error = "GENERATION_SCHEMA_CHANGED"
        elif job["generation_plan_id"] is not None and (
            generation["generation_plan_id"] != job["generation_plan_id"]
            or generation["physical_index"] != job["physical_index"]
            or generation["version"] != job["generation_version"]
        ):
            fence_error = "GENERATION_PROVENANCE_CHANGED"
        else:
            fence_error = _boundary_error(job, scopes)
        if fence_error is not None:
            result = _close(connection, work, "superseded", fence_error)
        else:
            if managed:
                verified = connection.execute(
                    text(
                        "UPDATE platform.generation_rebuild r "
                        "SET index_verified_at=clock_timestamp() WHERE " + OWNED + " RETURNING 1"
                    ),
                    work,
                ).scalar_one_or_none()
                if verified is None:
                    raise LeaseLost()
            if job["phase"] == "scan":
                result, repairs, processed, enqueued = _scan(connection, work, job, checkpoint)
            elif job["phase"] == "drain":
                result = _drain(connection, work, job)
            else:
                result = _close(connection, work, "failed", "INVALID_REBUILD_PHASE")
    for source, items in repairs.items():
        for start in range(0, len(items), 100):
            request_items(
                engine,
                work["tenant_id"],
                source,
                items[start : start + 100],
                "generation_rebuild_materialization",
            )
    record_batch(processed, enqueued)
    record_outcome(result)
    return result
