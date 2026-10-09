"""Durable deletion authority, exact owned execution, and external reconciliation."""

import json
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, RowMapping, text
from sqlalchemy.exc import IntegrityError

from search_platform.configuration import compiled_index_construction, serving_baseline
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_cleanup import GenerationCleanupStatus
from search_platform.indexing.compiled_index import construction_body, contract_digest
from search_platform.indexing.document import index_name
from search_platform.indexing.rebuild import _require_controller
from search_platform.indexing.rollback import _prior_activation, _provenance
from search_platform.indexing.store import lock_resource, lock_tenant
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.tenancy.authentication import Claims, authenticated_transaction

OWNED = """c.tenant_id=:tenant_id AND c.placement_bucket=:placement_bucket
  AND c.generation_id=:generation_id AND c.cleanup_id=:cleanup_id AND c.status='cleaning'
  AND c.lease_token=:lease_token AND c.lease_until>clock_timestamp()"""


def _status(row: RowMapping, duplicate: bool = False) -> GenerationCleanupStatus:
    values = {
        field: row[field] for field in GenerationCleanupStatus.model_fields if field != "duplicate"
    }
    for field in ("cleanup_id", "generation_id", "retirement_id", "abandonment_id"):
        if values[field] is not None:
            values[field] = str(values[field])
    return GenerationCleanupStatus(**values, duplicate=duplicate)


def _target(connection: Connection, tenant: str, generation: UUID) -> RowMapping:
    target = (
        connection.execute(
            text("""SELECT * FROM platform.search_generation
          WHERE tenant_id=:tenant AND generation_id=:generation FOR UPDATE"""),
            {"tenant": tenant, "generation": generation},
        )
        .mappings()
        .one_or_none()
    )
    if target is None:
        raise AcceptanceError(404, "GENERATION_NOT_FOUND", "Generation was not found.")
    if target["state"] not in ("retired", "abandoned"):
        raise AcceptanceError(
            409,
            "GENERATION_NOT_RETIRED",
            "Cleanup requires a retired or explicitly abandoned generation.",
        )
    if target["generation_plan_id"] is None:
        raise AcceptanceError(
            409, "LEGACY_CLEANUP_NOT_SUPPORTED", "Legacy index ownership cannot be proved."
        )
    eligible = connection.execute(
        text("SELECT platform.generation_cleanup_eligible(:tenant,:generation)"),
        {"tenant": tenant, "generation": generation},
    ).scalar_one()
    if not eligible:
        raise AcceptanceError(
            409, "CLEANUP_NOT_ELIGIBLE", "Retirement evidence or unfinished work prevents cleanup."
        )
    return target


def _cleanup_provenance(connection: Connection, target: RowMapping) -> tuple[Any, str]:
    if target["state"] == "retired":
        return _provenance(connection, target, _prior_activation(connection, target))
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
    if (
        construction is None
        or not (
            (construction["status"] == "completed" and construction["verified_at"] is not None)
            or (
                construction["status"] == "failed"
                and construction["last_error_code"] == "GENERATION_ABANDONED"
            )
        )
        or construction["physical_index"] != target["physical_index"]
        or construction["generation_plan_id"] != target["generation_plan_id"]
        or construction["index_contract_digest"] != digest
    ):
        raise AcceptanceError(
            409, "CLEANUP_OWNERSHIP_CONFLICT", "Recorded construction ownership cannot be proved."
        )
    return artifact, digest


def request(
    engine: Engine,
    claims: Claims,
    generation_id: UUID,
    cleanup_id: UUID,
    request_id: str,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> GenerationCleanupStatus:
    try:
        with authenticated_transaction(engine, claims) as (connection, context):
            lock_tenant(connection, context.tenant_id)
            _require_controller(connection, context.tenant_id, context.source_id, lock=True)
            params = {
                "tenant": context.tenant_id,
                "generation": generation_id,
                "cleanup": cleanup_id,
            }
            existing = (
                connection.execute(
                    text("""SELECT * FROM platform.generation_cleanup
              WHERE tenant_id=:tenant AND (generation_id=:generation OR cleanup_id=:cleanup)"""),
                    params,
                )
                .mappings()
                .all()
            )
            if existing:
                if (
                    len(existing) != 1
                    or existing[0]["cleanup_id"] != cleanup_id
                    or existing[0]["generation_id"] != generation_id
                ):
                    raise AcceptanceError(
                        409, "IDEMPOTENCY_CONFLICT", "Cleanup identity or target already used."
                    )
                return _status(existing[0], True)
            target = _target(connection, context.tenant_id, generation_id)
            artifact, digest = _cleanup_provenance(connection, target)
            body = construction_body(
                artifact, compiled_index_construction._ownership(target, digest)
            )
            if target["physical_index"] != index_name(generation_id):
                raise AcceptanceError(
                    409, "CLEANUP_OWNERSHIP_CONFLICT", "Physical index identity is incoherent."
                )
            fence, _ = serving_baseline.serving_fence(connection, context.tenant_id)
            if checkpoint:
                checkpoint("before_persistence")
            row = (
                connection.execute(
                    text("""INSERT INTO platform.generation_cleanup
              (placement_bucket,tenant_id,generation_id,cleanup_id,retirement_id,abandonment_id,generation_plan_id,
               physical_index,generation_version,generation_epoch,generation_snapshot,
               expected_serving_fence,index_contract_digest,ownership,requested_principal_id,
               requested_source_id,requested_request_id)
              SELECT g.placement_bucket,g.tenant_id,g.generation_id,:cleanup,r.retirement_id,
                a.abandonment_id,g.generation_plan_id,g.physical_index,g.version,g.epoch,to_jsonb(g),:fence,:digest,
                CAST(:ownership AS jsonb),:principal,:source,:request
              FROM platform.search_generation g LEFT JOIN platform.generation_retirement r
                USING (placement_bucket,tenant_id,generation_id)
              LEFT JOIN platform.generation_abandonment a USING (placement_bucket,tenant_id,generation_id)
              WHERE g.tenant_id=:tenant AND g.generation_id=:generation RETURNING *"""),
                    {
                        **params,
                        "fence": fence,
                        "digest": digest,
                        "ownership": json.dumps(body["mappings"]["_meta"]),
                        "principal": claims.sub,
                        "source": context.source_id,
                        "request": request_id,
                    },
                )
                .mappings()
                .one()
            )
            return _status(row)
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise AcceptanceError(
                409, "IDEMPOTENCY_CONFLICT", "Cleanup identity or target already used."
            ) from exc
        raise


def read(engine: Engine, claims: Claims, generation_id: UUID) -> GenerationCleanupStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        _require_controller(connection, context.tenant_id, context.source_id)
        row = (
            connection.execute(
                text("""SELECT * FROM platform.generation_cleanup
          WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation cleanup not found.")
        return _status(row)


def claim(engine: Engine, tenant: str, worker: str, lease: int = 30) -> dict[str, Any] | None:
    if not 1 <= lease <= 300 or not worker or len(worker) > 128:
        raise ValueError("Invalid claim parameters")
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
          SELECT placement_bucket,tenant_id,generation_id FROM platform.generation_cleanup
          WHERE tenant_id=:tenant AND ((status IN ('pending','retry_wait') AND next_attempt_at<=clock_timestamp())
            OR (status='cleaning' AND lease_until<=clock_timestamp()))
          ORDER BY next_attempt_at,requested_at,generation_id FOR UPDATE SKIP LOCKED LIMIT 1)
          UPDATE platform.generation_cleanup c SET status='cleaning',worker_id=:worker,lease_token=:token,
            lease_until=clock_timestamp()+:lease*interval '1 second',attempts=c.attempts+1,
            started_at=COALESCE(started_at,clock_timestamp()),updated_at=clock_timestamp()
          FROM candidate q WHERE (c.placement_bucket,c.tenant_id,c.generation_id)=
            (q.placement_bucket,q.tenant_id,q.generation_id) RETURNING c.*"""),
                {"tenant": tenant, "worker": worker, "lease": lease, "token": uuid4()},
            )
            .mappings()
            .one_or_none()
        )
    return None if row is None else dict(row)


def _owned(connection: Connection, work: dict[str, Any]) -> RowMapping:
    job = (
        connection.execute(
            text("SELECT * FROM platform.generation_cleanup c WHERE " + OWNED + " FOR UPDATE"), work
        )
        .mappings()
        .one_or_none()
    )
    if job is None:
        raise LeaseLost()
    return job


def _proof(connection: Connection, work: dict[str, Any]) -> tuple[RowMapping, dict[str, Any], str]:
    lock_tenant(connection, work["tenant_id"])
    job = _owned(connection, work)
    lock_resource(connection, job["generation_id"])
    target = _target(connection, job["tenant_id"], job["generation_id"])
    snapshot = connection.execute(
        text("""SELECT to_jsonb(g) FROM platform.search_generation g
      WHERE tenant_id=:tenant_id AND generation_id=:generation_id"""),
        dict(job),
    ).scalar_one()
    historical_snapshot = {"analyzer_version": "1.0", **job["generation_snapshot"]}
    if snapshot != historical_snapshot:
        raise AcceptanceError(
            409, "CLEANUP_GENERATION_FENCE_STALE", "Cleanup generation snapshot changed."
        )
    artifact, digest = _cleanup_provenance(connection, target)
    body = construction_body(artifact, compiled_index_construction._ownership(target, digest))
    if digest != job["index_contract_digest"] or body["mappings"]["_meta"] != job["ownership"]:
        raise AcceptanceError(
            409, "CLEANUP_OWNERSHIP_CONFLICT", "Cleanup ownership evidence changed."
        )
    # Retirement is terminal. A newer serving transition does not reopen this
    # resource; each attempt captures a fresh fence while holding the tenant lock.
    fence, _ = serving_baseline.serving_fence(connection, job["tenant_id"])
    _owned(connection, work)  # Lock waits must not extend deletion authority past expiry.
    return job, body, fence


def retry(
    engine: Engine,
    work: dict[str, Any],
    code: str,
    *,
    terminal: bool = False,
    message: str | None = None,
    invalidated: bool = False,
) -> bool:
    # Infrastructure failures remain recoverable even after many ambiguous deletes.
    status = "invalidated" if invalidated else "failed" if terminal else "retry_wait"
    with worker_transaction(engine, work["tenant_id"]) as connection:
        changed = connection.execute(
            text(
                """UPDATE platform.generation_cleanup c
          SET status=:status,last_error_code=:code,last_error_message=:message,
            next_attempt_at=clock_timestamp()+:delay*interval '1 second',
            completed_at=CASE WHEN :terminal THEN clock_timestamp() ELSE NULL END,
            worker_id=NULL,lease_token=NULL,lease_until=NULL,updated_at=clock_timestamp()
          WHERE """
                + OWNED
                + " RETURNING 1"
            ),
            {
                **work,
                "status": status,
                "code": code[:64],
                "message": (message or code)[:512],
                "delay": min(300, 2 ** min(int(work["attempts"]), 9)),
                "terminal": terminal or invalidated,
            },
        ).scalar_one_or_none()
    return changed is not None


def process(
    engine: Engine,
    adapter: OpenSearch,
    work: dict[str, Any],
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> bool:
    try:
        # Commit physical incarnation evidence before the destructive call. A
        # restart never substitutes a newly observed index UUID for this identity.
        with worker_transaction(engine, work["tenant_id"]) as connection:
            job, body, _ = _proof(connection, work)
            observed = adapter.observe_cleanup_index(job["physical_index"], body, job["index_uuid"])
            connection.execute(
                text(
                    """UPDATE platform.generation_cleanup c
              SET index_uuid=COALESCE(index_uuid,:uuid),identity_verified_at=clock_timestamp(),
                updated_at=clock_timestamp() WHERE """
                    + OWNED
                ),
                {**work, "uuid": observed},
            )
        if checkpoint:
            checkpoint("before_delete")
        with worker_transaction(engine, work["tenant_id"]) as connection:
            job, body, fence = _proof(connection, work)
            adapter.observe_cleanup_index(job["physical_index"], body, job["index_uuid"])
            _owned(connection, work)

            def authorize_delete() -> None:
                _owned(connection, work)

            observation = adapter.delete_cleanup_index(
                job["physical_index"],
                body,
                job["index_uuid"],
                before_delete=authorize_delete,
            )
            if checkpoint:
                checkpoint("after_delete")
            _owned(connection, work)
            changed = connection.execute(
                text(
                    """UPDATE platform.generation_cleanup c
              SET status='cleaned',deletion_observation=:observation,execution_serving_fence=:fence,
                completed_at=clock_timestamp(),updated_at=clock_timestamp(),last_error_code=NULL,
                last_error_message=NULL,worker_id=NULL,lease_token=NULL,lease_until=NULL
              WHERE """
                    + OWNED
                    + " RETURNING 1"
                ),
                {**work, "observation": observation, "fence": fence},
            ).scalar_one_or_none()
            if changed is None:
                raise LeaseLost()
            if checkpoint:
                checkpoint("before_completion_commit")
        if checkpoint:
            checkpoint("after_completion")
        return True
    except LeaseLost:
        return False
    except AcceptanceError as exc:
        retry(engine, work, exc.error.code, invalidated=True)
        return False
    except EngineFailure as exc:
        retry(engine, work, exc.code, terminal=exc.terminal)
        return False
    except Exception:
        retry(engine, work, "CLEANUP_PROCESSING_FAILED")
        return False
