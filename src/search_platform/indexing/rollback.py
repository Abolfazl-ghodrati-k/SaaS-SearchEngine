"""Durable rollback to one retained, plan-bound, canonically converged index."""

import json
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.configuration import compiled_index_construction, serving_baseline
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_rollback import GenerationRollbackStatus
from search_platform.indexing.compiled_index import construction_body, contract_digest
from search_platform.indexing.rebuild import _require_controller
from search_platform.indexing.store import lock_tenant
from search_platform.indexing.validation import (
    _boundary_digest,
    _clean_boundary,
    _request_boundary,
)
from search_platform.infrastructure.tracing import workflow
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.tenancy.authentication import Claims, authenticated_transaction

OWNED = """r.placement_bucket=:placement_bucket AND r.tenant_id=:tenant_id
  AND r.rollback_id=:rollback_id AND r.status='rolling_back'
  AND r.lease_token=:lease_token AND r.lease_until>clock_timestamp()"""
MAX_ATTEMPTS = 8


def _status(row: RowMapping | dict[str, Any], duplicate: bool = False) -> GenerationRollbackStatus:
    fields = GenerationRollbackStatus.model_fields.keys() - {"duplicate"}
    value = {field: row[field] for field in fields}
    for field in (
        "rollback_id",
        "target_generation_id",
        "prior_activation_id",
        "source_generation_id",
    ):
        value[field] = str(value[field])
    return GenerationRollbackStatus(**value, duplicate=duplicate)


def _target(connection: Connection, tenant: str, generation_id: UUID) -> RowMapping:
    row = (
        connection.execute(
            text("""SELECT * FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": tenant, "generation": generation_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AcceptanceError(404, "GENERATION_NOT_FOUND", "Rollback target was not found.")
    return row


def _prior_activation(connection: Connection, target: RowMapping) -> RowMapping:
    if target["generation_plan_id"] is None:
        raise AcceptanceError(
            409,
            "LEGACY_ROLLBACK_NOT_SUPPORTED",
            "Legacy generations lack the physical-index ownership proof required for rollback.",
        )
    row = (
        connection.execute(
            text("""SELECT * FROM platform.plan_generation_activation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": target["tenant_id"], "generation": target["generation_id"]},
        )
        .mappings()
        .one_or_none()
    )
    if row is None or row["status"] != "active":
        raise AcceptanceError(
            409,
            "ROLLBACK_ACTIVATION_EVIDENCE_REQUIRED",
            "The target has no completed plan-bound activation evidence.",
        )
    return row


def _provenance(
    connection: Connection, target: RowMapping | dict[str, Any], activation: RowMapping
) -> tuple[Any, str]:
    compiled_index_construction._verify_plan_binding(connection, target)
    artifact = compiled_index_construction._load_artifact(connection, target)
    digest = contract_digest(artifact)
    construction = (
        connection.execute(
            text("""SELECT * FROM platform.generation_index_construction
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": target["tenant_id"], "generation": target["generation_id"]},
        )
        .mappings()
        .one_or_none()
    )
    pairs = (
        ("generation_plan_id", "generation_plan_id"),
        ("registry_id", "registry_id"),
        ("registry_revision", "target_registry_revision"),
        ("compilation_id", "compilation_id"),
        ("compiled_semantic_digest", "compiled_semantic_digest"),
        ("physical_index", "physical_index"),
        ("schema_version", "schema_version"),
    )
    if (
        construction is None
        or construction["status"] != "completed"
        or construction["verified_at"] is None
        or construction["physical_index"] != target["physical_index"]
        or construction["generation_plan_id"] != target["generation_plan_id"]
        or construction["index_contract_digest"] != digest
        or activation["status"] != "active"
        or activation["generation_id"] != target["generation_id"]
        or activation["index_contract_digest"] != digest
        or any(activation[left] != target[right] for left, right in pairs)
    ):
        raise AcceptanceError(
            500,
            "ROLLBACK_PROVENANCE_FAILURE",
            "Retained generation construction or activation provenance is incoherent.",
        )
    return artifact, digest


def request(
    engine: Engine,
    claims: Claims,
    rollback_id: UUID,
    target_generation_id: UUID,
    request_id: str,
) -> GenerationRollbackStatus:
    """Persist exact rollback intent and its immutable canonical/serving fences."""
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        _require_controller(connection, context.tenant_id, context.source_id, lock=True)
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.generation_rollback
                  WHERE tenant_id=:tenant AND rollback_id=:rollback"""),
                {"tenant": context.tenant_id, "rollback": rollback_id},
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if existing["target_generation_id"] != target_generation_id:
                raise AcceptanceError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "Rollback identity already targets another generation.",
                )
            return _status(existing, True)

        target = _target(connection, context.tenant_id, target_generation_id)
        if target["state"] != "retained":
            raise AcceptanceError(
                409,
                "GENERATION_NOT_RETAINED",
                "Rollback requires an explicitly retained non-serving generation.",
            )
        activation = _prior_activation(connection, target)
        _, digest = _provenance(connection, target, activation)
        source = serving_baseline.current_generation(connection, context.tenant_id)
        if source is None:
            raise AcceptanceError(
                409, "SERVING_GENERATION_REQUIRED", "No current serving generation exists."
            )
        if source["generation_id"] == target_generation_id:
            raise AcceptanceError(409, "GENERATION_ALREADY_ACTIVE", "Target is already serving.")
        boundary = _request_boundary(connection, context.tenant_id, context.source_id)
        if not boundary:
            raise AcceptanceError(
                403, "GENERATION_CONTROL_FORBIDDEN", "No authoritative tenant scope exists."
            )
        fence, _ = serving_baseline.serving_fence(connection, context.tenant_id)
        row = (
            connection.execute(
                text("""INSERT INTO platform.generation_rollback
                  (placement_bucket,tenant_id,rollback_id,target_generation_id,
                   target_generation_version,target_generation_epoch,
                   target_generation_activated_at,target_physical_index,
                   target_schema_version,generation_plan_id,registry_id,registry_revision,
                   compilation_id,compiled_semantic_digest,index_contract_digest,
                   prior_activation_id,prior_activation_serving_version,
                   source_generation_id,source_generation_version,source_generation_epoch,
                   source_generation_activated_at,expected_serving_fence,
                   applicability_boundary,applicability_digest,requested_principal_id,
                   requested_source_id,requested_request_id)
                  VALUES (:placement_bucket,:tenant_id,:rollback_id,:target_generation_id,
                   :target_generation_version,:target_generation_epoch,
                   :target_generation_activated_at,:target_physical_index,
                   :target_schema_version,:generation_plan_id,:registry_id,:registry_revision,
                   :compilation_id,:compiled_semantic_digest,:index_contract_digest,
                   :prior_activation_id,:prior_activation_serving_version,
                   :source_generation_id,:source_generation_version,:source_generation_epoch,
                   :source_generation_activated_at,:expected_serving_fence,
                   CAST(:applicability_boundary AS jsonb),:applicability_digest,
                   :requested_principal_id,:requested_source_id,:requested_request_id)
                  RETURNING *"""),
                {
                    "placement_bucket": target["placement_bucket"],
                    "tenant_id": context.tenant_id,
                    "rollback_id": rollback_id,
                    "target_generation_id": target_generation_id,
                    "target_generation_version": target["version"],
                    "target_generation_epoch": target["epoch"],
                    "target_generation_activated_at": target["activated_at"],
                    "target_physical_index": target["physical_index"],
                    "target_schema_version": target["schema_version"],
                    "generation_plan_id": target["generation_plan_id"],
                    "registry_id": target["registry_id"],
                    "registry_revision": target["target_registry_revision"],
                    "compilation_id": target["compilation_id"],
                    "compiled_semantic_digest": target["compiled_semantic_digest"],
                    "index_contract_digest": digest,
                    "prior_activation_id": activation["generation_activation_id"],
                    "prior_activation_serving_version": activation["serving_generation_version"],
                    "source_generation_id": source["generation_id"],
                    "source_generation_version": source["version"],
                    "source_generation_epoch": source["epoch"],
                    "source_generation_activated_at": source["activated_at"],
                    "expected_serving_fence": fence,
                    "applicability_boundary": json.dumps(boundary),
                    "applicability_digest": _boundary_digest(boundary),
                    "requested_principal_id": claims.sub,
                    "requested_source_id": context.source_id,
                    "requested_request_id": request_id,
                },
            )
            .mappings()
            .one()
        )
        return _status(row)


def read(engine: Engine, claims: Claims, rollback_id: UUID) -> GenerationRollbackStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        _require_controller(connection, context.tenant_id, context.source_id)
        row = (
            connection.execute(
                text("""SELECT * FROM platform.generation_rollback
                  WHERE tenant_id=:tenant AND rollback_id=:rollback"""),
                {"tenant": context.tenant_id, "rollback": rollback_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation rollback not found.")
        return _status(row)


def claim(engine: Engine, tenant: str, worker: str, lease: int = 30) -> dict[str, Any] | None:
    if not 1 <= lease <= 300:
        raise ValueError("Invalid lease duration")
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
                  SELECT placement_bucket,tenant_id,rollback_id
                  FROM platform.generation_rollback WHERE tenant_id=:tenant
                    AND ((status IN ('pending','retry_wait')
                          AND next_attempt_at<=clock_timestamp())
                      OR (status='rolling_back' AND lease_until<=clock_timestamp()))
                  ORDER BY next_attempt_at,requested_at,rollback_id
                  FOR UPDATE SKIP LOCKED LIMIT 1)
                  UPDATE platform.generation_rollback r
                  SET status='rolling_back',worker_id=:worker,lease_token=:token,
                    lease_until=clock_timestamp()+:lease*interval '1 second',
                    attempts=r.attempts+1,started_at=COALESCE(started_at,clock_timestamp()),
                    last_error_code=NULL,updated_at=clock_timestamp()
                  FROM candidate c WHERE (r.placement_bucket,r.tenant_id,r.rollback_id)=
                    (c.placement_bucket,c.tenant_id,c.rollback_id) RETURNING r.*"""),
                {"tenant": tenant, "worker": worker, "token": uuid4(), "lease": lease},
            )
            .mappings()
            .one_or_none()
        )
    return None if row is None else dict(row)


def renew(engine: Engine, work: dict[str, Any], lease: int = 30) -> bool:
    if not 1 <= lease <= 300:
        raise ValueError("Invalid lease duration")
    with worker_transaction(engine, work["tenant_id"]) as connection:
        changed = connection.execute(
            text(
                """UPDATE platform.generation_rollback r SET
                  lease_until=clock_timestamp()+:lease*interval '1 second',
                  updated_at=clock_timestamp() WHERE """
                + OWNED
                + " RETURNING 1"
            ),
            {**work, "lease": lease},
        ).scalar_one_or_none()
    return changed is not None


def _owned(connection: Connection, work: dict[str, Any]) -> RowMapping:
    row = (
        connection.execute(
            text("SELECT * FROM platform.generation_rollback r WHERE " + OWNED + " FOR UPDATE"),
            work,
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise LeaseLost()
    return row


def _current_boundary(connection: Connection, tenant: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        text("""SELECT source_id,scope_id,mutation_revision,authority_generation,
          scope_epoch,placement_epoch FROM platform.lock_generation_catchup_boundary(:tenant)"""),
        {"tenant": tenant},
    ).mappings()
    return _clean_boundary([dict(row) for row in rows])


def _worker_proof(
    connection: Connection, work: dict[str, Any]
) -> tuple[RowMapping, RowMapping, RowMapping, Any, str]:
    lock_tenant(connection, work["tenant_id"])
    job = _owned(connection, work)
    target = (
        connection.execute(
            text("""SELECT * FROM platform.search_generation
              WHERE tenant_id=:tenant_id AND generation_id=:target_generation_id FOR UPDATE"""),
            dict(job),
        )
        .mappings()
        .one_or_none()
    )
    source = (
        connection.execute(
            text("""SELECT * FROM platform.search_generation
              WHERE tenant_id=:tenant_id AND generation_id=:source_generation_id FOR UPDATE"""),
            dict(job),
        )
        .mappings()
        .one_or_none()
    )
    if target is None or source is None:
        raise AcceptanceError(500, "ROLLBACK_GENERATION_MISSING", "Rollback generation is missing.")
    current = _current_boundary(connection, str(job["tenant_id"]))
    if current != _clean_boundary(list(job["applicability_boundary"])):
        raise AcceptanceError(
            409,
            "ROLLBACK_APPLICABILITY_STALE",
            "Canonical authority or mutation state changed after rollback creation.",
        )
    fence, _ = serving_baseline.serving_fence(connection, str(job["tenant_id"]))
    if (
        target["state"] != "retained"
        or target["version"] != job["target_generation_version"]
        or target["epoch"] != job["target_generation_epoch"]
        or target["activated_at"] != job["target_generation_activated_at"]
        or target["physical_index"] != job["target_physical_index"]
        or target["generation_plan_id"] != job["generation_plan_id"]
        or source["state"] != "active"
        or source["version"] != job["source_generation_version"]
        or source["epoch"] != job["source_generation_epoch"]
        or source["activated_at"] != job["source_generation_activated_at"]
        or fence != job["expected_serving_fence"]
    ):
        raise AcceptanceError(
            409,
            "ROLLBACK_SERVING_FENCE_STALE",
            "The serving source or retained target changed after rollback creation.",
        )
    activation = _prior_activation(connection, target)
    artifact, digest = _provenance(connection, target, activation)
    if (
        activation["generation_activation_id"] != job["prior_activation_id"]
        or activation["serving_generation_version"] != job["prior_activation_serving_version"]
        or digest != job["index_contract_digest"]
        or _boundary_digest(current) != job["applicability_digest"]
    ):
        raise AcceptanceError(
            500, "ROLLBACK_EVIDENCE_FAILURE", "Rollback evidence integrity failed."
        )
    return job, target, source, artifact, digest


def _release(
    connection: Connection,
    work: dict[str, Any],
    *,
    status: str = "pending",
    phase: str,
    code: str | None = None,
    delay: int = 0,
    extra: str = "",
    params: dict[str, Any] | None = None,
) -> str:
    changed = connection.execute(
        text(
            """UPDATE platform.generation_rollback r SET status=:status,phase=:phase,
              last_error_code=:code,next_attempt_at=clock_timestamp()+:delay*interval '1 second',
              worker_id=NULL,lease_token=NULL,lease_until=NULL,updated_at=clock_timestamp() """
            + extra
            + " WHERE "
            + OWNED
            + " RETURNING status"
        ),
        {
            **work,
            **(params or {}),
            "status": status,
            "phase": phase,
            "code": None if code is None else code[:64],
            "delay": delay,
        },
    ).scalar_one_or_none()
    if changed is None:
        raise LeaseLost()
    return str(changed)


def _close(connection: Connection, work: dict[str, Any], status: str, code: str) -> str:
    return _release(
        connection,
        work,
        status=status,
        phase="done",
        code=code,
        extra=",completed_at=clock_timestamp()",
    )


def _scan(connection: Connection, work: dict[str, Any], job: RowMapping) -> str:
    scopes = list(job["applicability_boundary"])
    scope_index = int(job["scope_index"])
    if scope_index >= len(scopes):
        return _release(connection, work, phase="drain")
    scope = scopes[scope_index]
    params = {
        **dict(job),
        "source": scope["source_id"],
        "scope": scope["scope_id"],
        "cursor": job["cursor_item_id"],
        "placement_epoch": scope["placement_epoch"],
    }
    rows = list(
        connection.execute(
            text("""SELECT c.item_id,c.incarnation,c.head_revision,c.domain_revision,
              c.projection_revision,c.lifecycle,m.item_id AS materialization_item_id,
              m.incarnation AS materialization_incarnation,m.source_head_revision,
              m.source_domain_revision,m.projection_revision AS materialization_revision,
              m.schema_version AS materialization_schema,
              m.placement_epoch AS materialization_placement_epoch,m.document,m.content_hash
              FROM platform.canonical_item c LEFT JOIN platform.item_materialization m
                USING (placement_bucket,tenant_id,item_id)
              WHERE c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
                AND c.source_id=:source AND c.scope_id=:scope AND c.item_id>:cursor
              ORDER BY c.item_id LIMIT :batch_size"""),
            params,
        ).mappings()
    )
    if any(
        row["materialization_item_id"] is None
        or row["materialization_incarnation"] != row["incarnation"]
        or row["source_head_revision"] != row["head_revision"]
        or row["source_domain_revision"] != row["domain_revision"]
        or row["materialization_revision"] != row["projection_revision"]
        or row["materialization_schema"] != "item-title-v1"
        or row["materialization_placement_epoch"] != scope["placement_epoch"]
        or row["document"].get("lifecycle") != row["lifecycle"]
        for row in rows
    ):
        return _release(
            connection,
            work,
            status="retry_wait",
            phase="scan",
            code="MATERIALIZATION_NOT_CURRENT",
            delay=min(300, 2 ** min(int(job["attempts"]), 8)),
        )
    upper = str(job["cursor_item_id"]) if not rows else str(rows[-1]["item_id"])
    enqueued = requirements = 0
    if rows:
        counts = connection.execute(
            text("""WITH batch AS MATERIALIZED (
              SELECT c.placement_bucket,c.tenant_id,c.item_id,c.incarnation,c.head_revision,
                m.projection_revision,m.document,m.content_hash
              FROM platform.canonical_item c JOIN platform.item_materialization m
                USING (placement_bucket,tenant_id,item_id)
              WHERE c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
                AND c.source_id=:source AND c.scope_id=:scope
                AND c.item_id>:cursor AND c.item_id<=:upper
                AND m.incarnation=c.incarnation AND m.source_head_revision=c.head_revision
                AND m.source_domain_revision=c.domain_revision
                AND m.projection_revision=c.projection_revision
                AND m.schema_version='item-title-v1'
                AND m.placement_epoch=:placement_epoch
                AND m.document->>'lifecycle'=c.lifecycle), requirement AS (
              INSERT INTO platform.generation_rebuild_item
                (placement_bucket,tenant_id,generation_id,item_id,
                 required_projection_revision,required_canonical_revision,
                 required_incarnation,required_materialization_hash)
              SELECT placement_bucket,tenant_id,:target_generation_id,item_id,
                projection_revision,head_revision,incarnation,content_hash FROM batch
              ON CONFLICT (placement_bucket,tenant_id,generation_id,item_id) DO UPDATE SET
                required_projection_revision=excluded.required_projection_revision,
                required_canonical_revision=excluded.required_canonical_revision,
                required_incarnation=excluded.required_incarnation,
                required_materialization_hash=excluded.required_materialization_hash,
                recorded_at=clock_timestamp()
              WHERE platform.generation_rebuild_item.required_projection_revision<
                    excluded.required_projection_revision
                 OR platform.generation_rebuild_item.required_incarnation<>
                    excluded.required_incarnation RETURNING 1), queued AS (
              INSERT INTO platform.index_work
                (placement_bucket,tenant_id,generation_id,item_id,projection_revision,
                 generation_epoch,incarnation,canonical_revision,materialization,
                 materialization_hash)
              SELECT placement_bucket,tenant_id,:target_generation_id,item_id,
                projection_revision,:target_generation_epoch,incarnation,head_revision,
                document,content_hash FROM batch ON CONFLICT DO NOTHING RETURNING 1)
              SELECT (SELECT count(*) FROM queued),(SELECT count(*) FROM requirement)"""),
            {**params, "upper": upper},
        ).one()
        enqueued, requirements = int(counts[0]), int(counts[1])
    complete = len(rows) < int(job["batch_size"])
    next_scope = scope_index + (1 if complete else 0)
    next_phase = "drain" if complete and next_scope >= len(scopes) else "scan"
    return _release(
        connection,
        work,
        phase=next_phase,
        extra=",scope_index=:next_scope,cursor_item_id=:next_cursor,"
        "processed_count=processed_count+:processed,enqueued_count=enqueued_count+:enqueued,"
        "requirement_update_count=requirement_update_count+:requirements",
        params={
            "next_scope": next_scope,
            "next_cursor": "" if complete else upper,
            "processed": len(rows),
            "enqueued": enqueued,
            "requirements": requirements,
        },
    )


def _drain(connection: Connection, work: dict[str, Any]) -> str:
    unsatisfied = connection.execute(
        text("""SELECT 1 FROM platform.generation_rebuild_item b
          LEFT JOIN LATERAL (SELECT p.* FROM platform.index_progress p
            WHERE (p.placement_bucket,p.tenant_id,p.generation_id,p.item_id)=
               (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
            LIMIT 1) p ON true
          WHERE b.placement_bucket=:placement_bucket AND b.tenant_id=:tenant_id
            AND b.generation_id=:target_generation_id AND (p.item_id IS NULL
              OR p.projection_revision<b.required_projection_revision
              OR (p.projection_revision=b.required_projection_revision AND
                (p.canonical_revision<b.required_canonical_revision
                 OR p.incarnation<>b.required_incarnation
                 OR p.materialization_hash<>b.required_materialization_hash))) LIMIT 1"""),
        work,
    ).scalar_one_or_none()
    if unsatisfied is None:
        return _release(connection, work, phase="commit")
    failed = connection.execute(
        text("""SELECT 1 FROM platform.generation_rebuild_item b
          JOIN platform.index_work w
            ON (w.placement_bucket,w.tenant_id,w.generation_id,w.item_id)=
               (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
             AND w.projection_revision>=b.required_projection_revision
          WHERE b.placement_bucket=:placement_bucket AND b.tenant_id=:tenant_id
            AND b.generation_id=:target_generation_id
            AND w.state IN ('quarantined','cancelled') LIMIT 1"""),
        work,
    ).scalar_one_or_none()
    if failed is not None:
        return _close(connection, work, "failed", "ROLLBACK_INDEX_FAILED")
    return _release(connection, work, phase="drain", delay=1)


def _transition(connection: Connection, row: RowMapping, actor: str) -> None:
    connection.execute(
        text("""INSERT INTO platform.generation_transition
          (placement_bucket,tenant_id,generation_id,version,state,actor)
          VALUES (:placement_bucket,:tenant_id,:generation_id,:version,:state,:actor)"""),
        {**dict(row), "actor": actor[:128]},
    )


def _commit(
    connection: Connection,
    work: dict[str, Any],
    job: RowMapping,
) -> str:
    actor = f"source:{job['requested_source_id']}"
    retained = (
        connection.execute(
            text("""UPDATE platform.search_generation SET state='retained',
              version=version+1,retained_at=clock_timestamp()
              WHERE tenant_id=:tenant_id AND generation_id=:source_generation_id
                AND state='active' AND version=:source_generation_version
                AND epoch=:source_generation_epoch
                AND activated_at=:source_generation_activated_at RETURNING *"""),
            dict(job),
        )
        .mappings()
        .one_or_none()
    )
    if retained is None:
        raise AcceptanceError(409, "ROLLBACK_SERVING_FENCE_STALE", "Serving source changed.")
    _transition(connection, retained, actor)
    activated = (
        connection.execute(
            text("""UPDATE platform.search_generation SET state='active',version=version+1,
              activated_at=clock_timestamp(),retained_at=NULL
              WHERE tenant_id=:tenant_id AND generation_id=:target_generation_id
                AND state='retained' AND version=:target_generation_version
                AND epoch=:target_generation_epoch RETURNING *"""),
            dict(job),
        )
        .mappings()
        .one_or_none()
    )
    if activated is None:
        raise AcceptanceError(409, "ROLLBACK_TARGET_FENCE_STALE", "Rollback target changed.")
    _transition(connection, activated, actor)
    result_fence = serving_baseline.semantic_digest(
        {
            "generation_id": str(activated["generation_id"]),
            "version": activated["version"],
            "epoch": activated["epoch"],
            "placement_bucket": activated["placement_bucket"],
            "activated_at": activated["activated_at"].isoformat(),
        }
    )
    changed = connection.execute(
        text(
            """UPDATE platform.generation_rollback r SET status='rolled_back',phase='done',
              result_source_generation_version=:source_version,
              result_target_generation_version=:target_version,
              result_serving_fence=:result_fence,index_verified_at=COALESCE(index_verified_at,
                clock_timestamp()),completed_at=clock_timestamp(),updated_at=clock_timestamp(),
              last_error_code=NULL,worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE """
            + OWNED
            + " RETURNING status"
        ),
        {
            **work,
            "source_version": retained["version"],
            "target_version": activated["version"],
            "result_fence": result_fence,
        },
    ).scalar_one_or_none()
    if changed is None:
        raise LeaseLost()
    return str(changed)


@workflow("generation.rollback", transition=True)
def process(engine: Engine, adapter: Any, work: dict[str, Any]) -> str:
    """Verify, converge one bounded page, or atomically publish the rollback target."""
    try:
        with worker_transaction(engine, work["tenant_id"]) as connection:
            job, target, _, artifact, digest = _worker_proof(connection, work)
            name = str(target["physical_index"])
            body = construction_body(
                artifact, compiled_index_construction._ownership(target, digest)
            )
        adapter.ready()
        adapter.verify_compiled(name, body, require_empty=False)
        if job["phase"] == "commit":
            adapter.refresh(name)
        with worker_transaction(engine, work["tenant_id"]) as connection:
            job, _, _, _, _ = _worker_proof(connection, work)
            connection.execute(
                text(
                    "UPDATE platform.generation_rollback r SET index_verified_at=clock_timestamp() WHERE "
                    + OWNED
                ),
                work,
            )
            if job["phase"] == "scan":
                return _scan(connection, work, job)
            if job["phase"] == "drain":
                return _drain(connection, work)
            if job["phase"] == "commit":
                return _commit(connection, work, job)
            return _close(connection, work, "failed", "INVALID_ROLLBACK_PHASE")
    except AcceptanceError as exc:
        status = "failed" if exc.status >= 500 else "invalidated"
        with worker_transaction(engine, work["tenant_id"]) as connection:
            return _close(connection, work, status, exc.error.code)


def retry(engine: Engine, work: dict[str, Any], code: str, *, terminal: bool = False) -> bool:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        if terminal or int(work["attempts"]) >= MAX_ATTEMPTS:
            _close(
                connection,
                work,
                "failed",
                code if terminal else "ROLLBACK_RETRY_EXHAUSTED",
            )
        else:
            _release(
                connection,
                work,
                status="retry_wait",
                phase=str(work["phase"]),
                code=code,
                delay=min(300, 2 ** min(int(work["attempts"]), 8)),
            )
    return True
