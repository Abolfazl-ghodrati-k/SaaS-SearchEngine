"""Durable changed-scope canonical catch-up for one rebuilt generation."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from opentelemetry import metrics
from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.configuration import compiled_index_construction
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_catchup import (
    GenerationCatchupStatus,
    PlanGenerationCatchupStatus,
)
from search_platform.indexing import attempts as recovery_attempts
from search_platform.indexing.compiled_index import construction_body, contract_digest
from search_platform.indexing.document import canonical_json
from search_platform.indexing.rebuild import _require_controller
from search_platform.indexing.store import lock_tenant
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.reconciliation.store import request_items
from search_platform.tenancy.authentication import Claims, authenticated_transaction

OWNED = """c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
  AND c.generation_id=:generation_id AND c.catchup_id=:catchup_id AND c.status='catching_up'
  AND c.lease_token=:lease_token AND c.lease_until>clock_timestamp()"""

_meter = metrics.get_meter("search_platform.generation_catchup")
_STATES = ("pending", "catching_up", "retry_wait", "caught_up", "superseded", "failed")
_PHASES = ("capture", "scan", "drain", "converge", "done")
_latest_counts = {(state, phase): 0 for state in _STATES for phase in _PHASES}


def _observe_jobs(_: metrics.CallbackOptions) -> list[metrics.Observation]:
    return [
        metrics.Observation(value, {"state": state, "phase": phase})
        for (state, phase), value in _latest_counts.items()
    ]


_jobs = _meter.create_observable_gauge(
    "generation_catchup.jobs",
    callbacks=[_observe_jobs],
    description="Latest authorized catch-up job count by state and phase.",
)
_oldest_actionable_age = _meter.create_histogram(
    "generation_catchup.oldest_actionable_age",
    unit="s",
    description="Age of an actionable generation catch-up job.",
)
_completed = _meter.create_counter("generation_catchup.completed")
_processed = _meter.create_counter("generation_catchup.processed_canonical_items")
_enqueued = _meter.create_counter("generation_catchup.enqueued_index_work")
_retries = _meter.create_counter("generation_catchup.retries")


def _record(status: str, processed: int = 0, enqueued: int = 0) -> None:
    try:
        if processed:
            _processed.add(processed)
        if enqueued:
            _enqueued.add(enqueued)
        if status == "retry_wait":
            _retries.add(1)
        elif status in ("caught_up", "superseded", "failed"):
            _completed.add(1, {"state": status})
    except Exception:
        pass


def _record_status(row: RowMapping, age: Any) -> None:
    try:
        for key in _latest_counts:
            _latest_counts[key] = 0
        _latest_counts[(str(row["status"]), str(row["phase"]))] = 1
        if age is not None:
            _oldest_actionable_age.record(float(age))
    except Exception:
        pass


def _status(row: RowMapping, duplicate: bool = False) -> GenerationCatchupStatus:
    return GenerationCatchupStatus(
        generation_id=str(row["generation_id"]),
        status=row["status"],
        phase=row["phase"],
        pass_count=row["pass_count"],
        changed_scope_count=len(row["changed_scopes"]),
        scope_index=row["scope_index"],
        cursor_item_id=row["cursor_item_id"],
        batch_size=row["batch_size"],
        processed_count=row["processed_count"],
        enqueued_count=row["enqueued_count"],
        requirement_update_count=row["requirement_update_count"],
        attempts=row["attempts"],
        next_attempt_at=row["next_attempt_at"],
        last_error_code=row["last_error_code"],
        requested_at=row["requested_at"],
        started_at=row["started_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
        duplicate=duplicate,
    )


def _plan_status(
    row: RowMapping | dict[str, Any], duplicate: bool = False
) -> PlanGenerationCatchupStatus:
    return PlanGenerationCatchupStatus(
        catchup_id=row["catchup_id"],
        attempt_number=row["attempt_number"],
        supersedes_id=row["supersedes_id"],
        is_current=row["is_current"],
        tenant_id=row["tenant_id"],
        generation_id=str(row["generation_id"]),
        generation_plan_id=row["generation_plan_id"],
        physical_index=row["physical_index"],
        generation_version=row["generation_version"],
        generation_epoch=row["generation_epoch"],
        schema_version=row["schema_version"],
        index_contract_digest=row["index_contract_digest"],
        rebuild_baseline_digest=row["rebuild_baseline_digest"],
        target_digest=row["target_digest"],
        starting_boundary=row["starting_boundary"],
        target_boundary=row["target_boundary"],
        status=row["status"],
        phase=row["phase"],
        pass_count=row["pass_count"],
        changed_scope_count=len(row["changed_scopes"]),
        scope_index=row["scope_index"],
        cursor_item_id=row["cursor_item_id"],
        batch_size=row["batch_size"],
        processed_count=row["processed_count"],
        enqueued_count=row["enqueued_count"],
        requirement_update_count=row["requirement_update_count"],
        converged_requirement_count=row["converged_requirement_count"],
        attempts=row["attempts"],
        next_attempt_at=row["next_attempt_at"],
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


def _boundary_digest(boundary: list[dict[str, Any]]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(boundary).encode()).hexdigest()


def _fixed_target(
    baseline: list[dict[str, Any]], target: list[dict[str, Any]]
) -> list[dict[str, str]]:
    old = {(entry["source_id"], entry["scope_id"]): entry for entry in baseline}
    new = {(entry["source_id"], entry["scope_id"]): entry for entry in target}
    if old.keys() != new.keys():
        raise AcceptanceError(
            409,
            "GENERATION_CATCHUP_SUPERSEDED",
            "Authority scope topology changed after the rebuild baseline.",
        )
    changed: list[dict[str, str]] = []
    for key, before in old.items():
        after = new[key]
        if (
            any(
                before[field] != after[field]
                for field in ("authority_generation", "scope_epoch", "placement_epoch")
            )
            or after["mutation_revision"] < before["mutation_revision"]
        ):
            raise AcceptanceError(
                409,
                "GENERATION_CATCHUP_SUPERSEDED",
                "Authority or scope fences changed after the rebuild baseline.",
            )
        if after["mutation_revision"] > before["mutation_revision"]:
            changed.append({"source_id": key[0], "scope_id": key[1]})
    return changed


def request(engine: Engine, claims: Claims, generation: UUID) -> GenerationCatchupStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        _require_controller(connection, context.tenant_id, context.source_id, lock=True)
        existing = (
            connection.execute(
                text(
                    "SELECT * FROM platform.generation_catchup WHERE tenant_id=:tenant "
                    "AND generation_id=:generation"
                ),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if existing["generation_plan_id"] is not None:
                raise AcceptanceError(
                    409,
                    "PLAN_BOUND_CATCHUP_REQUIRED",
                    "Plan-bound generations require the plan-scoped catch-up resource.",
                )
            if existing["status"] == "caught_up":
                current = [
                    dict(row)
                    for row in connection.execute(
                        text(
                            "SELECT * FROM platform.capture_generation_rebuild_boundary"
                            "(:tenant,:source)"
                        ),
                        {"tenant": context.tenant_id, "source": context.source_id},
                    ).mappings()
                ]
                old = {
                    (entry["source_id"], entry["scope_id"]): entry
                    for entry in existing["target_boundary"]
                }
                new = {(entry["source_id"], entry["scope_id"]): entry for entry in current}
                unchanged = old.keys() == new.keys() and all(
                    all(
                        before[field] == new[key][field]
                        for field in (
                            "mutation_revision",
                            "authority_generation",
                            "scope_epoch",
                            "placement_epoch",
                        )
                    )
                    for key, before in old.items()
                )
                if not unchanged:
                    existing = (
                        connection.execute(
                            text("""UPDATE platform.generation_catchup SET status='pending',
                          phase='converge',completed_at=NULL,next_attempt_at=clock_timestamp(),
                          last_error_code=NULL,updated_at=clock_timestamp()
                          WHERE tenant_id=:tenant AND generation_id=:generation
                            AND status='caught_up' RETURNING *"""),
                            {"tenant": context.tenant_id, "generation": generation},
                        )
                        .mappings()
                        .one()
                    )
            return _status(existing, True)
        rebuild = (
            connection.execute(
                text("""SELECT r.*,g.state FROM platform.generation_rebuild r
              JOIN platform.search_generation g USING (placement_bucket,tenant_id,generation_id)
              WHERE r.tenant_id=:tenant AND r.generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if rebuild is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation rebuild not found.")
        if rebuild["generation_plan_id"] is not None:
            raise AcceptanceError(
                409,
                "PLAN_BOUND_CATCHUP_REQUIRED",
                "Plan-bound generations require the plan-scoped catch-up resource.",
            )
        if rebuild["status"] != "rebuilt" or rebuild["state"] != "building":
            raise AcceptanceError(
                409,
                "GENERATION_NOT_CATCHUP_READY",
                "Generation baseline rebuild is not complete and building.",
            )
        connection.execute(
            text("""INSERT INTO platform.generation_catchup
              (placement_bucket,tenant_id,generation_id,generation_epoch,schema_version,
               placement_epoch,requested_by_source_id,starting_boundary,target_boundary)
              VALUES (:placement_bucket,:tenant_id,:generation_id,:generation_epoch,:schema_version,
                :placement_epoch,:requested_by_source_id,CAST(:boundary AS jsonb),CAST(:boundary AS jsonb))"""),
            {**dict(rebuild), "boundary": json.dumps(rebuild["boundary"])},
        )
        row = (
            connection.execute(
                text(
                    "SELECT * FROM platform.generation_catchup WHERE tenant_id=:tenant "
                    "AND generation_id=:generation"
                ),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one()
        )
        return _status(row)


def _verify_plan_resource(
    connection: Connection,
    generation: RowMapping | dict[str, Any],
    row: RowMapping | dict[str, Any],
) -> None:
    if (
        row["generation_plan_id"] != generation["generation_plan_id"]
        or row["physical_index"] != generation["physical_index"]
        or row["generation_version"] != generation["version"]
        or row["generation_epoch"] != generation["epoch"]
        or row["schema_version"] != generation["schema_version"]
    ):
        raise AcceptanceError(
            500,
            "GENERATION_CATCHUP_PROVENANCE_FAILURE",
            "Catch-up generation provenance integrity failed.",
        )
    rebuild = (
        connection.execute(
            text("""SELECT * FROM platform.generation_rebuild
              WHERE placement_bucket=:bucket AND tenant_id=:tenant
                AND generation_id=:generation"""),
            {
                "bucket": generation["placement_bucket"],
                "tenant": generation["tenant_id"],
                "generation": generation["generation_id"],
            },
        )
        .mappings()
        .one_or_none()
    )
    if (
        rebuild is None
        or rebuild["status"] != "rebuilt"
        or rebuild["completed_at"] is None
        or rebuild["generation_plan_id"] != row["generation_plan_id"]
        or rebuild["physical_index"] != row["physical_index"]
        or rebuild["generation_version"] != row["generation_version"]
        or rebuild["index_contract_digest"] != row["index_contract_digest"]
        or rebuild["baseline_digest"] != row["rebuild_baseline_digest"]
        or rebuild["boundary"] != row["starting_boundary"]
        or _boundary_digest(list(row["target_boundary"])) != row["target_digest"]
    ):
        raise AcceptanceError(
            500,
            "GENERATION_CATCHUP_PROVENANCE_FAILURE",
            "Catch-up rebuild or boundary provenance integrity failed.",
        )


def request_plan(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
    request_id: str,
    *,
    catchup_id: UUID | None = None,
    supersedes_id: UUID | None = None,
) -> PlanGenerationCatchupStatus:
    """Capture one immutable, bounded post-rebuild target for one exact generation."""
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        generation = compiled_index_construction._generation_for_plan(
            connection, context.tenant_id, registry_id, activation_id, plan_id
        )
        _require_controller(connection, context.tenant_id, context.source_id, lock=True)
        existing, previous = recovery_attempts.select_attempt(
            connection, generation, "catchup", catchup_id, supersedes_id
        )
        if existing is not None:
            return _plan_status(existing, True)
        if catchup_id is not None:
            recovery_attempts.applicable(connection, generation)
            validating = connection.execute(
                text("""SELECT 1 FROM platform.generation_validation
              WHERE tenant_id=:tenant AND generation_id=:generation
              AND status IN ('pending','validating','retry_wait')"""),
                {"tenant": context.tenant_id, "generation": generation["generation_id"]},
            ).scalar_one_or_none()
            if validating:
                raise AcceptanceError(
                    409,
                    "VALIDATION_IN_PROGRESS",
                    "Finish the authoritative validation before creating catch-up recovery.",
                )
        if previous is not None:
            recovery_attempts.relinquish(connection, generation, "catchup")

        rebuild = (
            connection.execute(
                text("""SELECT * FROM platform.generation_rebuild
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation["generation_id"]},
            )
            .mappings()
            .one_or_none()
        )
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
            or generation["seed_cursor"] is not None
            or (generation["seeding_complete"] and previous is None)
            or rebuild is None
            or rebuild["status"] != "rebuilt"
            or rebuild["completed_at"] is None
            or rebuild["generation_plan_id"] != plan_id
            or construction is None
            or construction["status"] != "completed"
            or construction["verified_at"] is None
            or construction["completed_at"] is None
        ):
            raise AcceptanceError(
                409,
                "GENERATION_NOT_CATCHUP_READY",
                "Generation rebuild is not complete and eligible for bounded catch-up.",
            )
        compiled_index_construction._verify_plan_binding(connection, generation)
        artifact = compiled_index_construction._load_artifact(connection, generation)
        digest = contract_digest(artifact)
        if (
            rebuild["physical_index"] != generation["physical_index"]
            or rebuild["generation_version"] != generation["version"]
            or rebuild["generation_epoch"] != generation["epoch"]
            or rebuild["index_contract_digest"] != digest
            or construction["generation_plan_id"] != plan_id
            or construction["physical_index"] != generation["physical_index"]
            or construction["index_contract_digest"] != digest
        ):
            raise AcceptanceError(
                500,
                "GENERATION_CATCHUP_PROVENANCE_FAILURE",
                "Generation rebuild or compiled-index provenance integrity failed.",
            )
        target_rows = list(
            connection.execute(
                text("SELECT * FROM platform.capture_generation_rebuild_boundary(:tenant,:source)"),
                {"tenant": context.tenant_id, "source": context.source_id},
            ).mappings()
        )
        if not target_rows:
            raise AcceptanceError(
                403, "GENERATION_CONTROL_FORBIDDEN", "No authoritative tenant scope exists."
            )
        baseline = list(rebuild["boundary"])
        target = [dict(row) for row in target_rows]
        changed = _fixed_target(baseline, target)
        if previous is not None and previous["status"] == "caught_up":
            changed = _fixed_target(list(previous["target_boundary"]), target)
        row = (
            connection.execute(
                text("""INSERT INTO platform.generation_catchup
                  (placement_bucket,tenant_id,generation_id,generation_epoch,schema_version,
                   placement_epoch,requested_by_source_id,status,phase,starting_boundary,
                   target_boundary,changed_scopes,pass_count,generation_plan_id,physical_index,
                   generation_version,index_contract_digest,rebuild_baseline_digest,target_digest,
                   requested_principal_id,requested_request_id,catchup_id,supersedes_id)
                  VALUES (:bucket,:tenant,:generation,:epoch,:schema,:placement_epoch,:source,
                    'pending',:phase,CAST(:baseline AS jsonb),CAST(:target AS jsonb),
                    CAST(:changed AS jsonb),:pass_count,:plan,:physical,:version,:contract,
                    :baseline_digest,:target_digest,:principal,:request,:catchup_id,:supersedes_id) RETURNING *"""),
                {
                    "bucket": generation["placement_bucket"],
                    "tenant": context.tenant_id,
                    "generation": generation["generation_id"],
                    "epoch": generation["epoch"],
                    "schema": generation["schema_version"],
                    "placement_epoch": rebuild["placement_epoch"],
                    "source": context.source_id,
                    "phase": "scan" if changed else "drain",
                    "baseline": json.dumps(baseline),
                    "target": json.dumps(target),
                    "changed": json.dumps(changed),
                    "pass_count": 1 if changed else 0,
                    "plan": plan_id,
                    "physical": generation["physical_index"],
                    "version": generation["version"],
                    "contract": digest,
                    "baseline_digest": rebuild["baseline_digest"],
                    "target_digest": _boundary_digest(target),
                    "principal": claims.sub,
                    "request": request_id,
                    "catchup_id": catchup_id or uuid4(),
                    "supersedes_id": supersedes_id,
                },
            )
            .mappings()
            .one()
        )
        return _plan_status(row)


def read(engine: Engine, claims: Claims, generation: UUID) -> GenerationCatchupStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        _require_controller(connection, context.tenant_id, context.source_id)
        row = (
            connection.execute(
                text(
                    "SELECT * FROM platform.generation_catchup WHERE tenant_id=:tenant "
                    "AND generation_id=:generation"
                ),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation catch-up not found.")
        age = connection.execute(
            text("""SELECT EXTRACT(EPOCH FROM clock_timestamp()-requested_at)
              FROM platform.generation_catchup WHERE tenant_id=:tenant
                AND generation_id=:generation AND status IN ('pending','retry_wait')
                AND next_attempt_at<=clock_timestamp()"""),
            {"tenant": context.tenant_id, "generation": generation},
        ).scalar_one_or_none()
    _record_status(row, age)
    return _status(row)


def read_plan(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
    *,
    catchup_id: UUID | None = None,
) -> PlanGenerationCatchupStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        generation = compiled_index_construction._generation_for_plan(
            connection, context.tenant_id, registry_id, activation_id, plan_id
        )
        _require_controller(connection, context.tenant_id, context.source_id)
        if catchup_id is not None:
            return _plan_status(
                recovery_attempts.read_attempt(connection, generation, "catchup", catchup_id)
            )
        row = (
            connection.execute(
                text("""SELECT * FROM platform.generation_catchup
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
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation catch-up not found.")
        _verify_plan_resource(connection, generation, row)
        age = connection.execute(
            text("""SELECT EXTRACT(EPOCH FROM clock_timestamp()-requested_at)
              FROM platform.generation_catchup WHERE tenant_id=:tenant
                AND generation_id=:generation AND status IN ('pending','retry_wait')
                AND next_attempt_at<=clock_timestamp()"""),
            {"tenant": context.tenant_id, "generation": generation["generation_id"]},
        ).scalar_one_or_none()
    _record_status(row, age)
    return _plan_status(row)


def claim(engine: Engine, tenant: str, worker: str, lease: int = 30) -> dict[str, Any] | None:
    if not 1 <= lease <= 300:
        raise ValueError("Invalid lease duration")
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
              SELECT placement_bucket,tenant_id,generation_id FROM platform.generation_catchup
              WHERE tenant_id=:tenant AND ((status IN ('pending','retry_wait')
                AND next_attempt_at<=clock_timestamp()) OR
                (status='catching_up' AND lease_until<=clock_timestamp()))
              ORDER BY next_attempt_at,requested_at,generation_id FOR UPDATE SKIP LOCKED LIMIT 1)
              UPDATE platform.generation_catchup c SET status='catching_up',worker_id=:worker,
                lease_token=:token,lease_until=clock_timestamp()+:lease*interval '1 second',
                attempts=c.attempts+1,started_at=COALESCE(started_at,clock_timestamp()),
                updated_at=clock_timestamp() FROM candidate x
              WHERE (c.placement_bucket,c.tenant_id,c.generation_id)=
                (x.placement_bucket,x.tenant_id,x.generation_id) RETURNING c.*"""),
                {"tenant": tenant, "worker": worker, "token": uuid4(), "lease": lease},
            )
            .mappings()
            .one_or_none()
        )
    return None if row is None else dict(row)


def _snapshot(connection: Connection, tenant: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in connection.execute(
            text(
                "SELECT source_id,scope_id,mutation_revision,authority_generation,scope_epoch,"
                "placement_epoch,lifecycle_allowed FROM "
                "platform.lock_generation_catchup_boundary(:tenant)"
            ),
            {"tenant": tenant},
        ).mappings()
    ]


def _managed_index_contract(engine: Engine, work: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        job = (
            connection.execute(
                text("SELECT * FROM platform.generation_catchup c WHERE " + OWNED), work
            )
            .mappings()
            .one_or_none()
        )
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
        if job is None:
            raise LeaseLost()
        if generation is None or construction is None:
            raise EngineFailure("GENERATION_CATCHUP_PROVENANCE_FAILURE", True)
        _verify_plan_resource(connection, generation, job)
        if not recovery_attempts.actor_current(
            connection,
            job["tenant_id"],
            job["requested_by_source_id"],
            job["requested_principal_id"],
        ):
            raise AcceptanceError(
                409,
                "GENERATION_CONTROL_STALE",
                "The catch-up controller is no longer authoritative.",
            )
        if job["attempt_number"] > 1:
            recovery_attempts.applicable(connection, generation)
        if (
            generation["state"] != "building"
            or generation["seeding_complete"]
            or construction["status"] != "completed"
            or construction["verified_at"] is None
            or construction["completed_at"] is None
            or construction["generation_plan_id"] != job["generation_plan_id"]
            or construction["physical_index"] != job["physical_index"]
            or construction["index_contract_digest"] != job["index_contract_digest"]
        ):
            raise EngineFailure("GENERATION_CATCHUP_FENCE_CHANGED", True)
        compiled_index_construction._verify_plan_binding(connection, generation)
        artifact = compiled_index_construction._load_artifact(connection, generation)
        digest = contract_digest(artifact)
        if digest != job["index_contract_digest"]:
            raise EngineFailure("GENERATION_CATCHUP_PROVENANCE_FAILURE", True)
        body = construction_body(
            artifact, compiled_index_construction._ownership(generation, digest)
        )
        return str(job["physical_index"]), body


def _compare(
    reference: list[dict[str, Any]], current: list[dict[str, Any]], controller: str
) -> tuple[str | None, list[dict[str, str]]]:
    if not current or not any(
        x["source_id"] == controller and x["lifecycle_allowed"] for x in current
    ):
        return "CONTROLLER_AUTHORITY_LOST", []
    old = {(x["source_id"], x["scope_id"]): x for x in reference}
    new = {(x["source_id"], x["scope_id"]): x for x in current}
    if old.keys() != new.keys():
        return "AUTHORITY_SCOPE_SET_CHANGED", []
    changed: list[dict[str, str]] = []
    for key, before in old.items():
        after = new[key]
        if any(
            before[name] != after[name]
            for name in ("authority_generation", "scope_epoch", "placement_epoch")
        ):
            return "AUTHORITY_FENCE_CHANGED", []
        if after["mutation_revision"] < before["mutation_revision"]:
            return "MUTATION_REVISION_REGRESSED", []
        if after["mutation_revision"] > before["mutation_revision"]:
            changed.append({"source_id": key[0], "scope_id": key[1]})
    return None, changed


def _release(
    connection: Connection,
    work: dict[str, Any],
    *,
    status: str,
    phase: str,
    code: str | None = None,
    delay: int = 0,
    extra: str = "",
    params: dict[str, Any] | None = None,
) -> str:
    changed = connection.execute(
        text(
            """UPDATE platform.generation_catchup c SET
      status=:status,phase=:phase,last_error_code=:code,
      next_attempt_at=clock_timestamp()+:delay*interval '1 second',updated_at=clock_timestamp(),
      worker_id=NULL,lease_token=NULL,lease_until=NULL """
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


def _close(
    connection: Connection, work: dict[str, Any], status: str, code: str | None = None
) -> str:
    params: dict[str, Any] = {}
    extra = ",completed_at=clock_timestamp()"
    if status == "caught_up" and work.get("generation_plan_id") is not None:
        params["converged"] = connection.execute(
            text("""SELECT count(*) FROM platform.generation_rebuild_item
              WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id
                AND generation_id=:generation_id"""),
            work,
        ).scalar_one()
        extra += ",converged_requirement_count=:converged"
    result = _release(
        connection,
        work,
        status=status,
        phase="done",
        code=code,
        extra=extra,
        params=params,
    )
    if status == "caught_up" and work.get("generation_plan_id") is not None:
        changed = connection.execute(
            text("""UPDATE platform.search_generation SET seeding_complete=true
              WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id
                AND generation_id=:generation_id AND generation_plan_id=:generation_plan_id
                AND version=:generation_version AND epoch=:generation_epoch
                AND state='building' AND NOT seeding_complete RETURNING 1"""),
            work,
        ).scalar_one_or_none()
        if changed is None:
            raise LeaseLost()
    return result


def _begin_pass(
    connection: Connection,
    work: dict[str, Any],
    job: RowMapping,
    current: list[dict[str, Any]],
    reference: list[dict[str, Any]],
) -> str:
    error, changed = _compare(reference, current, str(job["requested_by_source_id"]))
    if error:
        return _close(connection, work, "superseded", error)
    if not changed:
        return _close(connection, work, "caught_up")
    return _release(
        connection,
        work,
        status="pending",
        phase="scan",
        extra=",target_boundary=CAST(:target AS jsonb),changed_scopes=CAST(:scopes AS jsonb),"
        "scope_index=0,cursor_item_id='',pass_count=pass_count+1",
        params={"target": json.dumps(current), "scopes": json.dumps(changed)},
    )


def _scan_page(
    connection: Connection,
    work: dict[str, Any],
    job: RowMapping,
    checkpoint: Callable[[], None] | None,
) -> tuple[str, dict[str, list[str]], int, int, int]:
    scopes = job["changed_scopes"]
    scope = scopes[int(job["scope_index"])]
    params = {
        **work,
        "source": scope["source_id"],
        "scope": scope["scope_id"],
        "cursor": job["cursor_item_id"],
        "limit": job["batch_size"],
        "placement_epoch": job["placement_epoch"],
        "generation_epoch": job["generation_epoch"],
    }
    rows = list(
        connection.execute(
            text("""SELECT c.item_id,c.source_id,c.incarnation,c.head_revision,
      c.domain_revision,c.lifecycle,c.projection_revision,m.item_id AS materialization_item_id,
      m.incarnation AS materialization_incarnation,m.source_head_revision,m.source_domain_revision,
      m.projection_revision AS materialization_revision,m.schema_version AS materialization_schema,
      m.placement_epoch AS materialization_placement_epoch,m.document,m.content_hash
      FROM platform.canonical_item c LEFT JOIN platform.item_materialization m
        USING (placement_bucket,tenant_id,item_id)
      WHERE c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
        AND c.source_id=:source AND c.scope_id=:scope AND c.item_id>:cursor
        AND (CAST(:generation_plan_id AS text) IS NULL OR c.created_at<=:requested_at)
      ORDER BY c.item_id LIMIT :limit"""),
            params,
        ).mappings()
    )
    stale: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        current = (
            row["materialization_item_id"] is not None
            and row["materialization_incarnation"] == row["incarnation"]
            and row["source_head_revision"] == row["head_revision"]
            and row["source_domain_revision"] == row["domain_revision"]
            and row["materialization_revision"] == row["projection_revision"]
            and row["materialization_schema"] == "item-title-v1"
            and row["materialization_placement_epoch"] == job["placement_epoch"]
            and row["document"].get("lifecycle") == row["lifecycle"]
        )
        if not current:
            stale[str(row["source_id"])].append(str(row["item_id"]))
    if stale:
        delay = min(300, 2 ** min(int(job["attempts"]), 8))
        return (
            _release(
                connection,
                work,
                status="retry_wait",
                phase="scan",
                code="MATERIALIZATION_NOT_CURRENT",
                delay=delay,
            ),
            stale,
            0,
            0,
            0,
        )
    upper = str(job["cursor_item_id"]) if not rows else str(rows[-1]["item_id"])
    enqueued_count = requirement_count = 0
    if rows:
        counts = connection.execute(
            text("""WITH batch AS MATERIALIZED (
          SELECT c.placement_bucket,c.tenant_id,c.item_id,c.incarnation,c.head_revision,
            m.projection_revision,m.document,m.content_hash FROM platform.canonical_item c
          JOIN platform.item_materialization m USING (placement_bucket,tenant_id,item_id)
          WHERE c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
            AND c.source_id=:source AND c.scope_id=:scope AND c.item_id>:cursor AND c.item_id<=:upper
            AND (CAST(:generation_plan_id AS text) IS NULL OR c.created_at<=:requested_at)
            AND m.incarnation=c.incarnation AND m.source_head_revision=c.head_revision
            AND m.source_domain_revision=c.domain_revision AND m.projection_revision=c.projection_revision
            AND m.schema_version='item-title-v1' AND m.placement_epoch=:placement_epoch
            AND m.document->>'lifecycle'=c.lifecycle), requirements AS (
          INSERT INTO platform.generation_rebuild_item
            (placement_bucket,tenant_id,generation_id,item_id,required_projection_revision,
             required_canonical_revision,required_incarnation,required_materialization_hash)
          SELECT placement_bucket,tenant_id,:generation_id,item_id,projection_revision,
            head_revision,incarnation,content_hash FROM batch ON CONFLICT
            (placement_bucket,tenant_id,generation_id,item_id) DO UPDATE SET
            required_projection_revision=excluded.required_projection_revision,
            required_canonical_revision=excluded.required_canonical_revision,
            required_incarnation=excluded.required_incarnation,
            required_materialization_hash=excluded.required_materialization_hash,
            recorded_at=clock_timestamp()
          WHERE platform.generation_rebuild_item.required_projection_revision<excluded.required_projection_revision
             OR platform.generation_rebuild_item.required_incarnation<>excluded.required_incarnation RETURNING 1),
        queued AS (INSERT INTO platform.index_work
          (placement_bucket,tenant_id,generation_id,item_id,projection_revision,generation_epoch,
           incarnation,canonical_revision,materialization,materialization_hash)
          SELECT placement_bucket,tenant_id,:generation_id,item_id,projection_revision,
            :generation_epoch,incarnation,head_revision,document,content_hash FROM batch
          ON CONFLICT DO NOTHING RETURNING 1)
        SELECT (SELECT count(*) FROM queued),(SELECT count(*) FROM requirements)"""),
            {**params, "upper": upper},
        ).one()
        enqueued_count = int(counts[0])
        requirement_count = int(counts[1])
    complete = len(rows) < int(job["batch_size"])
    next_scope = int(job["scope_index"]) + (1 if complete else 0)
    next_phase = "drain" if complete and next_scope >= len(scopes) else "scan"
    next_cursor = "" if complete else upper
    if checkpoint:
        checkpoint()
    result = _release(
        connection,
        work,
        status="pending",
        phase=next_phase,
        extra=",cursor_item_id=:next_cursor,scope_index=:next_scope,"
        "processed_count=processed_count+:processed,"
        "enqueued_count=enqueued_count+:enqueued,"
        "requirement_update_count=requirement_update_count+:requirements",
        params={
            "next_cursor": next_cursor,
            "next_scope": next_scope,
            "processed": len(rows),
            "enqueued": enqueued_count,
            "requirements": requirement_count,
        },
    )
    return result, {}, len(rows), enqueued_count, requirement_count


def _drain(connection: Connection, work: dict[str, Any]) -> str:
    # A fresh generation can have stale selectivity statistics. Keep every
    # progress proof keyed to one unique root rather than a materialized scan.
    unsatisfied = connection.execute(
        text("""SELECT b.item_id FROM platform.generation_rebuild_item b
      LEFT JOIN LATERAL (SELECT p.* FROM platform.index_progress p
        WHERE (p.placement_bucket,p.tenant_id,p.generation_id,p.item_id)=
          (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
        LIMIT 1) p ON true
      WHERE b.placement_bucket=:placement_bucket AND b.tenant_id=:tenant_id
        AND b.generation_id=:generation_id AND (p.item_id IS NULL
          OR p.projection_revision<b.required_projection_revision
          OR (p.projection_revision=b.required_projection_revision AND
            (p.canonical_revision<b.required_canonical_revision
              OR p.incarnation<>b.required_incarnation
              OR p.materialization_hash<>b.required_materialization_hash))) LIMIT 1"""),
        work,
    ).scalar_one_or_none()
    if unsatisfied is None:
        return _release(connection, work, status="pending", phase="converge")
    failed = connection.execute(
        text("""SELECT 1 FROM platform.generation_rebuild_item b
      JOIN LATERAL (SELECT w.state FROM platform.index_work w
        WHERE (w.placement_bucket,w.tenant_id,w.generation_id,w.item_id)=
          (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
          AND w.projection_revision>=b.required_projection_revision
        ORDER BY w.projection_revision DESC LIMIT 1) w ON true
      LEFT JOIN LATERAL (SELECT p.* FROM platform.index_progress p
        WHERE (p.placement_bucket,p.tenant_id,p.generation_id,p.item_id)=
          (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
        LIMIT 1) p ON true
      WHERE b.placement_bucket=:placement_bucket AND b.tenant_id=:tenant_id
        AND b.generation_id=:generation_id AND (p.item_id IS NULL
          OR p.projection_revision<b.required_projection_revision
          OR (p.projection_revision=b.required_projection_revision AND
            (p.canonical_revision<b.required_canonical_revision
              OR p.incarnation<>b.required_incarnation
              OR p.materialization_hash<>b.required_materialization_hash)))
        AND w.state IN ('quarantined','cancelled') LIMIT 1"""),
        work,
    ).scalar_one_or_none()
    if failed:
        return _close(connection, work, "failed", "CATCHUP_INDEX_FAILED")
    return _release(connection, work, status="pending", phase="drain", delay=1)


def process(
    engine: Engine,
    work: dict[str, Any],
    checkpoint: Callable[[], None] | None = None,
    adapter: OpenSearch | None = None,
) -> str:
    managed = work.get("generation_plan_id") is not None
    if managed:
        if adapter is None:
            raise ValueError("Plan-bound catch-up requires an OpenSearch adapter")
        try:
            physical_index, expected = _managed_index_contract(engine, work)
            adapter.ready()
            adapter.verify_compiled(physical_index, expected, require_empty=False)
        except LeaseLost:
            raise
        except AcceptanceError as exc:
            retry(engine, work, exc.error.code, terminal=True)
            return "failed"
        except EngineFailure as exc:
            retry(engine, work, exc.code, terminal=exc.terminal)
            return "failed" if exc.terminal else "retry_wait"
    repairs: dict[str, list[str]] = {}
    processed = enqueued = 0
    with worker_transaction(engine, work["tenant_id"]) as connection:
        lock_tenant(connection, work["tenant_id"])
        current = _snapshot(connection, work["tenant_id"])
        generation = (
            connection.execute(
                text("""SELECT * FROM platform.search_generation
          WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id
            AND generation_id=:generation_id FOR UPDATE"""),
                work,
            )
            .mappings()
            .one_or_none()
        )
        job = (
            connection.execute(
                text(
                    "SELECT c.* FROM platform.generation_catchup c WHERE " + OWNED + " FOR UPDATE"
                ),
                work,
            )
            .mappings()
            .one_or_none()
        )
        if job is None:
            raise LeaseLost()
        if (
            generation is None
            or generation["state"] != "building"
            or (managed and generation["seeding_complete"])
        ):
            result = _close(connection, work, "superseded", "GENERATION_STATE_CHANGED")
        elif (
            generation["epoch"] != job["generation_epoch"]
            or generation["schema_version"] != job["schema_version"]
        ):
            result = _close(connection, work, "superseded", "GENERATION_FENCE_CHANGED")
        elif any(x["placement_epoch"] != job["placement_epoch"] for x in current):
            result = _close(connection, work, "superseded", "PLACEMENT_FENCE_CHANGED")
        else:
            if managed:
                connection.execute(
                    text(
                        """UPDATE platform.generation_catchup c SET index_verified_at=clock_timestamp()
                      WHERE """
                        + OWNED
                    ),
                    work,
                )
            reference = (
                job["starting_boundary"] if job["phase"] == "capture" else job["target_boundary"]
            )
            error, _ = _compare(reference, current, str(job["requested_by_source_id"]))
            if error:
                result = _close(connection, work, "superseded", error)
            elif job["phase"] == "capture" and managed:
                result = _close(connection, work, "failed", "INVALID_PLAN_CATCHUP_PHASE")
            elif job["phase"] == "capture":
                result = _begin_pass(connection, work, job, current, reference)
            elif job["phase"] == "scan":
                result, repairs, processed, enqueued, _ = _scan_page(
                    connection, work, job, checkpoint
                )
            elif job["phase"] == "drain":
                result = _drain(connection, work)
            elif job["phase"] == "converge" and managed:
                result = _close(connection, work, "caught_up")
            elif job["phase"] == "converge":
                result = _begin_pass(connection, work, job, current, job["target_boundary"])
            else:
                result = _close(connection, work, "failed", "INVALID_CATCHUP_PHASE")
    for source, items in repairs.items():
        for start in range(0, len(items), 100):
            request_items(
                engine,
                work["tenant_id"],
                source,
                items[start : start + 100],
                "generation_catchup_materialization",
            )
    _record(result, processed, enqueued)
    return result


def retry(engine: Engine, work: dict[str, Any], code: str, *, terminal: bool = False) -> bool:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        if terminal:
            result = _close(connection, work, "failed", code)
        else:
            result = _release(
                connection,
                work,
                status="retry_wait",
                phase=str(work["phase"]),
                code=code,
                delay=min(300, 2 ** min(int(work["attempts"]), 8)),
            )
    _record(result)
    return True
