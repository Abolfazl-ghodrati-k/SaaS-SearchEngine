"""Durable fenced validation of a caught-up non-serving generation."""

import hashlib
import json
import time
from typing import Any
from uuid import UUID, uuid4

from opentelemetry import metrics
from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.configuration import compiled_index_construction
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_validation import (
    GenerationValidationStatus,
    PlanGenerationValidationStatus,
)
from search_platform.indexing import attempts as recovery_attempts
from search_platform.indexing.catchup import _compare, _snapshot
from search_platform.indexing.compiled_index import construction_body, contract_digest
from search_platform.indexing.document import canonical_json, convert, identity, index_name
from search_platform.indexing.rebuild import _baseline_digest as _rebuild_digest
from search_platform.indexing.rebuild import _require_controller
from search_platform.indexing.store import lock_tenant
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.tenancy.authentication import Claims, authenticated_transaction

OWNED = """v.placement_bucket=:placement_bucket AND v.tenant_id=:tenant_id
  AND v.generation_id=:generation_id AND v.validation_id=:validation_id AND v.status='validating'
  AND v.lease_token=:lease_token AND v.lease_until>clock_timestamp()"""
BOUNDARY_FIELDS = (
    "source_id",
    "scope_id",
    "mutation_revision",
    "authority_generation",
    "scope_epoch",
    "placement_epoch",
)
TERMINAL = ("validated", "stale", "superseded", "failed")

_meter = metrics.get_meter("search_platform.generation_validation")
_STATES = ("pending", "validating", "retry_wait", *TERMINAL)
_PHASES = (
    "preflight",
    "reconcile",
    "aggregate",
    "query_checks",
    "performance",
    "finalize",
    "done",
)
_latest_counts = {(state, phase): 0 for state in _STATES for phase in _PHASES}


def _observe_jobs(_: metrics.CallbackOptions) -> list[metrics.Observation]:
    return [
        metrics.Observation(value, {"state": state, "phase": phase})
        for (state, phase), value in _latest_counts.items()
    ]


_jobs = _meter.create_observable_gauge("generation_validation.jobs", callbacks=[_observe_jobs])
_oldest = _meter.create_histogram("generation_validation.oldest_actionable_age", unit="s")
_completed = _meter.create_counter("generation_validation.completed")
_verified = _meter.create_counter("generation_validation.documents_verified")
_mismatches = _meter.create_counter("generation_validation.mismatches")
_query_checks = _meter.create_counter("generation_validation.query_checks")
_retries = _meter.create_counter("generation_validation.retries")


def _record(
    status: str,
    *,
    verified: int = 0,
    mismatches: dict[str, int] | None = None,
    query_passed: int = 0,
    query_failed: int = 0,
) -> None:
    try:
        if verified:
            _verified.add(verified)
        for kind, count in (mismatches or {}).items():
            if count:
                _mismatches.add(count, {"type": kind})
        if query_passed:
            _query_checks.add(query_passed, {"outcome": "passed"})
        if query_failed:
            _query_checks.add(query_failed, {"outcome": "failed"})
        if status == "retry_wait":
            _retries.add(1)
        elif status in TERMINAL:
            _completed.add(1, {"outcome": status})
    except Exception:
        pass


def _record_status(row: RowMapping, age: Any) -> None:
    try:
        for key in _latest_counts:
            _latest_counts[key] = 0
        _latest_counts[(str(row["status"]), str(row["phase"]))] = 1
        if age is not None:
            _oldest.record(float(age))
    except Exception:
        pass


def _status(row: RowMapping, duplicate: bool = False) -> GenerationValidationStatus:
    fields = GenerationValidationStatus.model_fields.keys() - {"duplicate"}
    value = {field: row[field] for field in fields}
    value["generation_id"] = str(value["generation_id"])
    return GenerationValidationStatus(**value, duplicate=duplicate)


def _plan_status(
    row: RowMapping | dict[str, Any], duplicate: bool = False
) -> PlanGenerationValidationStatus:
    return PlanGenerationValidationStatus(
        catchup_id=row["catchup_id"],
        attempt_number=row["attempt_number"],
        supersedes_id=row["supersedes_id"],
        is_current=row["is_current"],
        serving_fence=row["serving_fence"],
        validation_id=str(row["validation_id"]),
        tenant_id=row["tenant_id"],
        generation_id=str(row["generation_id"]),
        generation_plan_id=row["generation_plan_id"],
        activation_id=row["activation_id"],
        registry_id=row["registry_id"],
        registry_revision=row["registry_revision"],
        compilation_id=row["compilation_id"],
        compiled_semantic_digest=row["compiled_semantic_digest"],
        physical_index=row["physical_index"],
        generation_version=row["generation_version"],
        generation_epoch=row["generation_epoch"],
        schema_version=row["schema_version"],
        index_contract_digest=row["index_contract_digest"],
        rebuild_baseline_digest=row["rebuild_baseline_digest"],
        catchup_target_digest=row["catchup_target_digest"],
        observation_digest=row["observation_digest"],
        validation_observation=row["validation_boundary"],
        observation_classification=row["observation_classification"],
        status=row["status"],
        readiness_result=row["readiness_result"],
        phase=row["phase"],
        expected_documents=row["expected_documents"],
        verified_documents=row["verified_documents"],
        query_checks_passed=row["query_checks_passed"],
        query_checks_failed=row["query_checks_failed"],
        attempts=row["attempts"],
        next_attempt_at=row["next_attempt_at"],
        last_error_code=row["last_error_code"],
        requested_principal_id=row["requested_principal_id"],
        requested_source_id=row["requested_by_source_id"],
        requested_request_id=row["requested_request_id"],
        requested_at=row["requested_at"],
        started_at=row["started_at"],
        index_verified_at=row["index_verified_at"],
        convergence_verified_at=row["convergence_verified_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
        duplicate=duplicate,
    )


def _clean_boundary(boundary: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        [{field: entry[field] for field in BOUNDARY_FIELDS} for entry in boundary],
        key=lambda entry: (str(entry["source_id"]), str(entry["scope_id"])),
    )


def _request_boundary(connection: Connection, tenant: str, source: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        text("SELECT * FROM platform.capture_generation_rebuild_boundary(:tenant,:source)"),
        {"tenant": tenant, "source": source},
    ).mappings()
    return _clean_boundary([dict(row) for row in rows])


def _boundary_digest(boundary: list[dict[str, Any]]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(boundary).encode()).hexdigest()


def _classify_observation(reference: list[dict[str, Any]], current: list[dict[str, Any]]) -> str:
    old = {(entry["source_id"], entry["scope_id"]): entry for entry in reference}
    new = {(entry["source_id"], entry["scope_id"]): entry for entry in current}
    if old.keys() != new.keys():
        return "authority_invalidation"
    changed = False
    for key, before in old.items():
        after = new[key]
        if (
            any(
                before[field] != after[field]
                for field in ("authority_generation", "scope_epoch", "placement_epoch")
            )
            or after["mutation_revision"] < before["mutation_revision"]
        ):
            return "authority_invalidation"
        changed = changed or after["mutation_revision"] > before["mutation_revision"]
    return "ordinary_drift" if changed else "no_drift"


def request(engine: Engine, claims: Claims, generation: UUID) -> GenerationValidationStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        _require_controller(connection, context.tenant_id, context.source_id, lock=True)
        row = (
            connection.execute(
                text("""SELECT g.*,r.status AS rebuild_status,c.status AS catchup_status,
                  c.target_boundary,c.placement_epoch AS catchup_placement_epoch,
                  c.requested_by_source_id
                  FROM platform.search_generation g
                  LEFT JOIN platform.generation_rebuild r
                    USING (placement_bucket,tenant_id,generation_id)
                  LEFT JOIN platform.generation_catchup c
                    USING (placement_bucket,tenant_id,generation_id)
                  WHERE g.tenant_id=:tenant AND g.generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation not found.")
        if row["generation_plan_id"] is not None:
            raise AcceptanceError(
                409,
                "PLAN_BOUND_VALIDATION_REQUIRED",
                "Plan-bound generations require the plan-scoped validation resource.",
            )
        if (
            row["state"] != "building"
            or row["rebuild_status"] != "rebuilt"
            or row["catchup_status"] != "caught_up"
        ):
            raise AcceptanceError(
                409,
                "GENERATION_NOT_VALIDATION_READY",
                "Generation rebuild and catch-up must be complete and building.",
            )
        boundary = _clean_boundary(row["target_boundary"])
        current = _request_boundary(connection, context.tenant_id, context.source_id)
        if boundary != current:
            raise AcceptanceError(
                409,
                "GENERATION_CATCHUP_STALE",
                "Generation catch-up must reconverge before validation.",
            )
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.generation_validation
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if _clean_boundary(existing["validation_boundary"]) == boundary:
                return _status(existing, True)
            if existing["status"] not in TERMINAL:
                return _status(existing, True)
            existing = (
                connection.execute(
                    text("""UPDATE platform.generation_validation SET
                      generation_epoch=:generation_epoch,schema_version=:schema_version,
                      physical_index=:physical_index,placement_epoch=:placement_epoch,
                      validation_boundary=CAST(:boundary AS jsonb),status='pending',phase='preflight',
                      cursor_item_id='',expected_documents=0,verified_documents=0,
                      expected_active=0,expected_unpublished=0,expected_tombstoned=0,
                      missing_documents=0,stale_revision_count=0,hash_mismatch_count=0,
                      lifecycle_mismatch_count=0,tenant_mismatch_count=0,unexpected_documents=0,
                      query_checks_passed=0,query_checks_failed=0,visibility_retry_count=0,
                      max_batch_latency_ms=0,max_query_latency_ms=0,failure_samples='[]'::jsonb,
                      next_attempt_at=clock_timestamp(),last_error_code=NULL,completed_at=NULL,
                      updated_at=clock_timestamp()
                      WHERE tenant_id=:tenant AND generation_id=:generation RETURNING *"""),
                    {
                        **dict(row),
                        "tenant": context.tenant_id,
                        "generation": generation,
                        "generation_epoch": row["epoch"],
                        "placement_epoch": row["catchup_placement_epoch"],
                        "boundary": json.dumps(boundary),
                    },
                )
                .mappings()
                .one()
            )
            return _status(existing, True)
        connection.execute(
            text("""INSERT INTO platform.generation_validation
              (placement_bucket,tenant_id,generation_id,validation_id,generation_epoch,schema_version,
               physical_index,placement_epoch,requested_by_source_id,validation_boundary)
              VALUES (:placement_bucket,:tenant_id,:generation_id,:validation_id,:epoch,:schema_version,
                :physical_index,:catchup_placement_epoch,:requested_by_source_id,
                CAST(:boundary AS jsonb))"""),
            {**dict(row), "validation_id": uuid4(), "boundary": json.dumps(boundary)},
        )
        created = (
            connection.execute(
                text("""SELECT * FROM platform.generation_validation
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one()
        )
        return _status(created)


def _verify_plan_resource(
    connection: Connection,
    generation: RowMapping | dict[str, Any],
    row: RowMapping | dict[str, Any],
) -> None:
    construction = (
        connection.execute(
            text("""SELECT * FROM platform.generation_index_construction
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": generation["tenant_id"], "generation": generation["generation_id"]},
        )
        .mappings()
        .one_or_none()
    )
    rebuild = (
        connection.execute(
            text("""SELECT * FROM platform.generation_rebuild
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": generation["tenant_id"], "generation": generation["generation_id"]},
        )
        .mappings()
        .one_or_none()
    )
    catchup = (
        connection.execute(
            text("""SELECT * FROM platform.generation_catchup_attempt
              WHERE tenant_id=:tenant AND generation_id=:generation AND catchup_id=:catchup"""),
            {
                "tenant": generation["tenant_id"],
                "generation": generation["generation_id"],
                "catchup": row["catchup_id"],
            },
        )
        .mappings()
        .one_or_none()
    )
    generation_pairs = (
        ("generation_plan_id", "generation_plan_id"),
        ("activation_id", "activation_id"),
        ("registry_id", "registry_id"),
        ("target_registry_revision", "registry_revision"),
        ("compilation_id", "compilation_id"),
        ("compiled_semantic_digest", "compiled_semantic_digest"),
        ("physical_index", "physical_index"),
        ("epoch", "generation_epoch"),
        ("schema_version", "schema_version"),
    )
    if (
        any(generation[left] != row[right] for left, right in generation_pairs)
        or construction is None
        or construction["status"] != "completed"
        or construction["verified_at"] is None
        or construction["completed_at"] is None
        or construction["generation_plan_id"] != row["generation_plan_id"]
        or construction["index_contract_digest"] != row["index_contract_digest"]
        or rebuild is None
        or rebuild["status"] != "rebuilt"
        or rebuild["completed_at"] is None
        or rebuild["generation_plan_id"] != row["generation_plan_id"]
        or rebuild["baseline_digest"] != row["rebuild_baseline_digest"]
        or rebuild["index_contract_digest"] != row["index_contract_digest"]
        or _rebuild_digest(list(rebuild["boundary"]), str(rebuild["baseline_item_upper_bound"]))
        != row["rebuild_baseline_digest"]
        or catchup is None
        or catchup["status"] != "caught_up"
        or catchup["index_verified_at"] is None
        or catchup["completed_at"] is None
        or catchup["generation_plan_id"] != row["generation_plan_id"]
        or catchup["target_digest"] != row["catchup_target_digest"]
        or catchup["rebuild_baseline_digest"] != row["rebuild_baseline_digest"]
        or catchup["index_contract_digest"] != row["index_contract_digest"]
        or _boundary_digest(list(catchup["target_boundary"])) != row["catchup_target_digest"]
        or _boundary_digest(list(row["validation_boundary"])) != row["observation_digest"]
    ):
        raise AcceptanceError(
            500,
            "GENERATION_VALIDATION_PROVENANCE_FAILURE",
            "Plan-bound generation validation provenance integrity failed.",
        )


def request_plan(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
    request_id: str,
    *,
    validation_id: UUID | None = None,
    supersedes_id: UUID | None = None,
    catchup_id: UUID | None = None,
) -> PlanGenerationValidationStatus:
    """Capture immutable observation D and request readiness validation."""
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        generation = compiled_index_construction._generation_for_plan(
            connection, context.tenant_id, registry_id, activation_id, plan_id
        )
        _require_controller(connection, context.tenant_id, context.source_id, lock=True)
        existing, previous = recovery_attempts.select_attempt(
            connection, generation, "validation", validation_id, supersedes_id, catchup_id
        )
        if existing is not None:
            return _plan_status(existing, True)
        if validation_id is not None:
            recovery_attempts.applicable(connection, generation)
        if previous is not None:
            recovery_attempts.relinquish(connection, generation, "validation")

        construction = (
            connection.execute(
                text("""SELECT * FROM platform.generation_index_construction
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation["generation_id"]},
            )
            .mappings()
            .one_or_none()
        )
        rebuild = (
            connection.execute(
                text("""SELECT * FROM platform.generation_rebuild
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation["generation_id"]},
            )
            .mappings()
            .one_or_none()
        )
        catchup = (
            connection.execute(
                text("""SELECT * FROM platform.generation_catchup
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation["generation_id"]},
            )
            .mappings()
            .one_or_none()
        )
        if (
            generation["state"] != "building"
            or not generation["seeding_complete"]
            or construction is None
            or construction["status"] != "completed"
            or construction["verified_at"] is None
            or rebuild is None
            or rebuild["status"] != "rebuilt"
            or rebuild["completed_at"] is None
            or catchup is None
            or catchup["status"] != "caught_up"
            or catchup["completed_at"] is None
            or catchup["index_verified_at"] is None
        ):
            raise AcceptanceError(
                409,
                "GENERATION_NOT_VALIDATION_READY",
                "Construction, rebuild, catch-up, and seeding must be complete and non-serving.",
            )
        if catchup_id is not None and catchup["catchup_id"] != catchup_id:
            raise AcceptanceError(
                409, "CATCHUP_ATTEMPT_STALE", "Validation must bind the current catch-up attempt."
            )
        artifact = compiled_index_construction._load_artifact(connection, generation)
        digest = contract_digest(artifact)
        if (
            construction["generation_plan_id"] != plan_id
            or construction["physical_index"] != generation["physical_index"]
            or construction["index_contract_digest"] != digest
            or rebuild["generation_plan_id"] != plan_id
            or rebuild["physical_index"] != generation["physical_index"]
            or rebuild["generation_version"] != generation["version"]
            or rebuild["generation_epoch"] != generation["epoch"]
            or rebuild["index_contract_digest"] != digest
            or catchup["generation_plan_id"] != plan_id
            or catchup["physical_index"] != generation["physical_index"]
            or catchup["generation_version"] != generation["version"]
            or catchup["generation_epoch"] != generation["epoch"]
            or catchup["index_contract_digest"] != digest
            or catchup["rebuild_baseline_digest"] != rebuild["baseline_digest"]
            or catchup["starting_boundary"] != rebuild["boundary"]
            or _boundary_digest(list(catchup["target_boundary"])) != catchup["target_digest"]
        ):
            raise AcceptanceError(
                500,
                "GENERATION_VALIDATION_PROVENANCE_FAILURE",
                "Construction, rebuild, or catch-up provenance integrity failed.",
            )
        coverage = (
            connection.execute(
                text("""SELECT count(*) AS required,
              count(*) FILTER (WHERE p.item_id IS NULL
                OR p.projection_revision<b.required_projection_revision
                OR (p.projection_revision=b.required_projection_revision AND
                  (p.canonical_revision<b.required_canonical_revision
                    OR p.incarnation<>b.required_incarnation
                    OR p.materialization_hash<>b.required_materialization_hash))) AS incomplete
              FROM platform.generation_rebuild_item b
              LEFT JOIN LATERAL (SELECT p.* FROM platform.index_progress p
                WHERE (p.placement_bucket,p.tenant_id,p.generation_id,p.item_id)=
                  (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
                LIMIT 1) p ON true
              WHERE b.tenant_id=:tenant AND b.generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation["generation_id"]},
            )
            .mappings()
            .one()
        )
        if int(coverage["incomplete"]) or int(coverage["required"]) != int(
            catchup["converged_requirement_count"]
        ):
            raise AcceptanceError(
                409,
                "GENERATION_CONVERGENCE_INCOMPLETE",
                "Durable catch-up convergence evidence is incomplete.",
            )

        boundary = _request_boundary(connection, context.tenant_id, context.source_id)
        classification = _classify_observation(list(catchup["target_boundary"]), boundary)
        row = (
            connection.execute(
                text("""INSERT INTO platform.generation_validation
                  (placement_bucket,tenant_id,generation_id,validation_id,generation_epoch,
                   schema_version,physical_index,placement_epoch,requested_by_source_id,
                   validation_boundary,generation_plan_id,activation_id,registry_id,
                   registry_revision,compilation_id,compiled_semantic_digest,generation_version,
                   index_contract_digest,rebuild_baseline_digest,catchup_target_digest,
                   observation_digest,observation_classification,requested_principal_id,
                   requested_request_id,catchup_id,supersedes_id)
                  VALUES (:bucket,:tenant,:generation,:validation,:epoch,:schema,:physical,
                    :placement,:source,CAST(:boundary AS jsonb),:plan,:activation,:registry,
                    :revision,:compilation,:compiled_digest,:version,:contract,:baseline_digest,
                    :target_digest,:observation_digest,:classification,:principal,:request,:catchup_id,:supersedes_id)
                  RETURNING *"""),
                {
                    "bucket": generation["placement_bucket"],
                    "tenant": context.tenant_id,
                    "generation": generation["generation_id"],
                    "validation": validation_id or uuid4(),
                    "epoch": generation["epoch"],
                    "schema": generation["schema_version"],
                    "physical": generation["physical_index"],
                    "placement": catchup["placement_epoch"],
                    "source": context.source_id,
                    "boundary": json.dumps(boundary),
                    "plan": plan_id,
                    "activation": generation["activation_id"],
                    "registry": generation["registry_id"],
                    "revision": generation["target_registry_revision"],
                    "compilation": generation["compilation_id"],
                    "compiled_digest": generation["compiled_semantic_digest"],
                    "version": generation["version"],
                    "contract": digest,
                    "baseline_digest": rebuild["baseline_digest"],
                    "target_digest": catchup["target_digest"],
                    "observation_digest": _boundary_digest(boundary),
                    "classification": classification,
                    "principal": claims.sub,
                    "request": request_id,
                    "catchup_id": catchup["catchup_id"],
                    "supersedes_id": supersedes_id,
                },
            )
            .mappings()
            .one()
        )
        return _plan_status(row)


def read_plan(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
    *,
    validation_id: UUID | None = None,
) -> PlanGenerationValidationStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        generation = compiled_index_construction._generation_for_plan(
            connection, context.tenant_id, registry_id, activation_id, plan_id
        )
        _require_controller(connection, context.tenant_id, context.source_id)
        if validation_id is not None:
            return _plan_status(
                recovery_attempts.read_attempt(connection, generation, "validation", validation_id)
            )
        row = (
            connection.execute(
                text("""SELECT * FROM platform.generation_validation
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
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation validation not found.")
        _verify_plan_resource(connection, generation, row)
        return _plan_status(row)


def read(engine: Engine, claims: Claims, generation: UUID) -> GenerationValidationStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        _require_controller(connection, context.tenant_id, context.source_id)
        row = (
            connection.execute(
                text("""SELECT * FROM platform.generation_validation
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation validation not found.")
        if row["generation_plan_id"] is not None:
            raise AcceptanceError(
                409,
                "PLAN_BOUND_VALIDATION_REQUIRED",
                "Plan-bound generations require the plan-scoped validation resource.",
            )
        age = connection.execute(
            text("""SELECT EXTRACT(EPOCH FROM clock_timestamp()-requested_at)
              FROM platform.generation_validation WHERE tenant_id=:tenant
                AND generation_id=:generation AND status IN ('pending','retry_wait')
                AND next_attempt_at<=clock_timestamp()"""),
            {"tenant": context.tenant_id, "generation": generation},
        ).scalar_one_or_none()
    _record_status(row, age)
    return _status(row)


def claim(engine: Engine, tenant: str, worker: str, lease: int = 30) -> dict[str, Any] | None:
    if not 1 <= lease <= 300:
        raise ValueError("Invalid lease duration")
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
                  SELECT placement_bucket,tenant_id,generation_id
                  FROM platform.generation_validation WHERE tenant_id=:tenant
                    AND ((status IN ('pending','retry_wait') AND next_attempt_at<=clock_timestamp())
                      OR (status='validating' AND lease_until<=clock_timestamp()))
                  ORDER BY next_attempt_at,requested_at,generation_id
                  FOR UPDATE SKIP LOCKED LIMIT 1)
                  UPDATE platform.generation_validation v SET status='validating',worker_id=:worker,
                    lease_token=:token,lease_until=clock_timestamp()+:lease*interval '1 second',
                    attempts=v.attempts+1,started_at=COALESCE(started_at,clock_timestamp()),
                    updated_at=clock_timestamp() FROM candidate c
                  WHERE (v.placement_bucket,v.tenant_id,v.generation_id)=
                    (c.placement_bucket,c.tenant_id,c.generation_id) RETURNING v.*"""),
                {"tenant": tenant, "worker": worker, "token": uuid4(), "lease": lease},
            )
            .mappings()
            .one_or_none()
        )
    return None if row is None else dict(row)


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
            """UPDATE platform.generation_validation v SET status=:status,phase=:phase,
              last_error_code=:code,next_attempt_at=clock_timestamp()+:delay*interval '1 second',
              readiness_result=CASE WHEN generation_plan_id IS NULL THEN readiness_result
                WHEN :status='validated' THEN 'passed'
                WHEN :status='stale' THEN 'needs_catchup'
                WHEN :status='superseded' THEN 'invalidated'
                WHEN :status='failed' THEN 'failed' ELSE NULL END,
              updated_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL """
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
    connection: Connection,
    work: dict[str, Any],
    status: str,
    code: str | None = None,
    *,
    extra: str = "",
    params: dict[str, Any] | None = None,
) -> str:
    return _release(
        connection,
        work,
        status=status,
        phase="done",
        code=code,
        extra=extra + ",completed_at=clock_timestamp()",
        params=params,
    )


def _guard(connection: Connection, work: dict[str, Any]) -> tuple[RowMapping | None, str | None]:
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
            text("SELECT v.* FROM platform.generation_validation v WHERE " + OWNED + " FOR UPDATE"),
            work,
        )
        .mappings()
        .one_or_none()
    )
    if job is None:
        raise LeaseLost()
    if generation is None or generation["state"] != "building":
        return None, _close(connection, work, "superseded", "GENERATION_STATE_CHANGED")
    if (
        generation["epoch"] != job["generation_epoch"]
        or generation["schema_version"] != job["schema_version"]
        or generation["physical_index"] != job["physical_index"]
        or generation["physical_index"] != index_name(generation["generation_id"])
        or (
            job["generation_plan_id"] is not None
            and generation["version"] != job["generation_version"]
        )
    ):
        return None, _close(connection, work, "superseded", "GENERATION_FENCE_CHANGED")
    if job["generation_plan_id"] is None and any(
        entry["placement_epoch"] != job["placement_epoch"] for entry in current
    ):
        return None, _close(connection, work, "superseded", "PLACEMENT_FENCE_CHANGED")
    if job["generation_plan_id"] is not None:
        if not recovery_attempts.actor_current(
            connection,
            job["tenant_id"],
            job["requested_by_source_id"],
            job["requested_principal_id"],
        ):
            return None, _close(connection, work, "superseded", "GENERATION_CONTROL_STALE")
        current_catchup = connection.execute(
            text("""SELECT catchup_id FROM platform.generation_catchup
          WHERE tenant_id=:tenant_id AND generation_id=:generation_id AND status='caught_up'"""),
            work,
        ).scalar_one_or_none()
        if current_catchup != job["catchup_id"]:
            return None, _close(connection, work, "superseded", "CATCHUP_ATTEMPT_CHANGED")
        fence = connection.execute(
            text("SELECT platform.generation_cleanup_serving_fence(:tenant_id)"), work
        ).scalar_one()
        if fence != job["serving_fence"]:
            return None, _close(connection, work, "superseded", "GENERATION_SERVING_FENCE_STALE")
    error, changed = _compare(
        job["validation_boundary"], current, str(job["requested_by_source_id"])
    )
    if error:
        return None, _close(connection, work, "superseded", error)
    if changed:
        return None, _close(connection, work, "stale", "VALIDATION_BOUNDARY_STALE")
    return job, None


def _preflight_counts(connection: Connection, job: RowMapping) -> RowMapping:
    return (
        connection.execute(
            text("""SELECT count(*) AS total,
              count(*) FILTER (WHERE c.lifecycle='active') AS active,
              count(*) FILTER (WHERE c.lifecycle='unpublished') AS unpublished,
              count(*) FILTER (WHERE c.lifecycle='tombstoned') AS tombstoned,
              count(*) FILTER (WHERE m.item_id IS NULL OR m.incarnation<>c.incarnation
                OR m.source_head_revision<>c.head_revision
                OR m.source_domain_revision<>c.domain_revision
                OR m.projection_revision<>c.projection_revision
                OR m.schema_version<>'item-title-v1' OR m.placement_epoch<>:placement_epoch
                OR m.document->>'lifecycle'<>c.lifecycle) AS stale
              FROM platform.canonical_item c LEFT JOIN platform.item_materialization m
                USING (placement_bucket,tenant_id,item_id)
              WHERE c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id"""),
            dict(job),
        )
        .mappings()
        .one()
    )


def _expected_page(connection: Connection, job: RowMapping) -> list[RowMapping]:
    return list(
        connection.execute(
            text("""SELECT c.item_id,c.source_id,c.incarnation,c.head_revision,c.lifecycle,c.projection_revision,
              m.document,m.content_hash FROM platform.canonical_item c
              JOIN platform.item_materialization m USING (placement_bucket,tenant_id,item_id)
              WHERE c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
                AND c.item_id>:cursor_item_id ORDER BY c.item_id LIMIT :batch_size"""),
            dict(job),
        ).mappings()
    )


def _sample(reason: str, item: str) -> dict[str, str]:
    return {"item_id": item[:128], "reason": reason[:64]}


def _document_mismatches(
    expected: list[tuple[str, dict[str, Any]]], actual: list[dict[str, Any]]
) -> tuple[dict[str, int], list[dict[str, str]]]:
    counts = {"missing": 0, "stale_revision": 0, "hash": 0, "lifecycle": 0, "tenant": 0}
    samples: list[dict[str, str]] = []
    for (item, wanted), found in zip(expected, actual, strict=True):
        reason: str | None = None
        source = found.get("_source")
        if not found.get("found") or not isinstance(source, dict):
            counts["missing"] += 1
            reason = "MISSING_DOCUMENT"
        elif source.get("tenant_id") != wanted["tenant_id"]:
            counts["tenant"] += 1
            reason = "TENANT_MISMATCH"
        elif (
            source.get("incarnation") != wanted["incarnation"]
            or source.get("canonical_revision") != wanted["canonical_revision"]
            or source.get("projection_revision") != wanted["projection_revision"]
        ):
            counts["stale_revision"] += 1
            reason = "REVISION_OR_INCARNATION_MISMATCH"
        elif (
            source.get("lifecycle") != wanted["lifecycle"]
            or source.get("searchable") != wanted["searchable"]
        ):
            counts["lifecycle"] += 1
            reason = "LIFECYCLE_MISMATCH"
        elif source.get("projection_hash") != wanted["projection_hash"] or source != wanted:
            counts["hash"] += 1
            reason = "CONTENT_HASH_MISMATCH"
        elif found.get("_version") != wanted["projection_revision"]:
            counts["stale_revision"] += 1
            reason = "ENGINE_VERSION_MISMATCH"
        if reason and len(samples) < 10:
            samples.append(_sample(reason, item))
    return counts, samples


def _fail_documents(
    engine: Engine,
    work: dict[str, Any],
    counts: dict[str, int],
    samples: list[dict[str, str]],
) -> str:
    code = next(
        name
        for key, name in (
            ("missing", "MISSING_DOCUMENT"),
            ("tenant", "TENANT_MISMATCH"),
            ("stale_revision", "STALE_DOCUMENT_REVISION"),
            ("lifecycle", "LIFECYCLE_MISMATCH"),
            ("hash", "CONTENT_HASH_MISMATCH"),
        )
        if counts[key]
    )
    with worker_transaction(engine, work["tenant_id"]) as connection:
        result = _close(
            connection,
            work,
            "failed",
            code,
            extra=",missing_documents=missing_documents+:missing,"
            "stale_revision_count=stale_revision_count+:stale_revision,"
            "hash_mismatch_count=hash_mismatch_count+:hash,"
            "lifecycle_mismatch_count=lifecycle_mismatch_count+:lifecycle,"
            "tenant_mismatch_count=tenant_mismatch_count+:tenant,"
            "failure_samples=CAST(:samples AS jsonb)",
            params={**counts, "samples": json.dumps(samples)},
        )
    _record(result, mismatches=counts)
    return result


def _process_preflight(
    engine: Engine, adapter: OpenSearch, work: dict[str, Any], job: RowMapping, counts: RowMapping
) -> str:
    if job["generation_plan_id"] is None:
        with worker_transaction(engine, work["tenant_id"]) as connection:
            analyzer_version = connection.execute(
                text(
                    "SELECT analyzer_version FROM platform.search_generation WHERE tenant_id=:tenant_id AND generation_id=:generation_id"
                ),
                work,
            ).scalar_one()
        adapter.verify_validation_structure(UUID(str(job["generation_id"])), analyzer_version)
    if int(counts["stale"]):
        with worker_transaction(engine, work["tenant_id"]) as connection:
            return _close(connection, work, "failed", "MATERIALIZATION_NOT_CURRENT")
    with worker_transaction(engine, work["tenant_id"]) as connection:
        return _release(
            connection,
            work,
            status="pending",
            phase="reconcile",
            extra=",expected_documents=:total,expected_active=:active,"
            "expected_unpublished=:unpublished,expected_tombstoned=:tombstoned,"
            "index_verified_at=CASE WHEN generation_plan_id IS NULL THEN index_verified_at "
            "ELSE clock_timestamp() END,"
            "convergence_verified_at=CASE WHEN generation_plan_id IS NULL "
            "THEN convergence_verified_at ELSE clock_timestamp() END",
            params={
                key: int(counts[key]) for key in ("total", "active", "unpublished", "tombstoned")
            },
        )


def _process_reconcile(
    engine: Engine,
    adapter: OpenSearch,
    work: dict[str, Any],
    job: RowMapping,
    rows: list[RowMapping],
) -> str:
    started = time.perf_counter()
    from search_platform.indexing.document import generation_catalog_schema, generation_grouping

    with worker_transaction(engine, str(job["tenant_id"])) as connection:
        grouping = generation_grouping(connection, str(job["tenant_id"]), job["generation_id"])
        catalog_schema = generation_catalog_schema(
            connection, str(job["tenant_id"]), job["generation_id"]
        )
    expected = [
        (
            str(row["item_id"]),
            convert(
                row["document"],
                str(job["tenant_id"]),
                str(row["item_id"]),
                row["incarnation"],
                int(row["head_revision"]),
                int(row["projection_revision"]),
                str(row["content_hash"]),
                source_id=str(row["source_id"]),
                include_catalog=catalog_schema.startswith("catalog-index-"),
                catalog_schema=catalog_schema,
                grouping=grouping,
            ),
        )
        for row in rows
    ]
    actual = (
        adapter.mget(
            UUID(str(job["generation_id"])),
            [identity(str(job["tenant_id"]), item) for item, _ in expected],
        )
        if expected
        else []
    )
    elapsed = (time.perf_counter() - started) * 1000
    mismatches, samples = _document_mismatches(expected, actual)
    if any(mismatches.values()):
        return _fail_documents(engine, work, mismatches, samples)
    if expected:
        visible_hits = adapter.search_documents(
            UUID(str(job["generation_id"])),
            [identity(str(job["tenant_id"]), item) for item, _ in expected],
        )
        by_id = {str(hit.get("_id")): {**hit, "found": True} for hit in visible_hits}
        visible = [
            by_id.get(identity(str(job["tenant_id"]), item), {"found": False})
            for item, _ in expected
        ]
        visibility_mismatches, _ = _document_mismatches(expected, visible)
        if any(visibility_mismatches.values()):
            with worker_transaction(engine, work["tenant_id"]) as connection:
                if int(job["visibility_retry_count"]) < 5:
                    result = _release(
                        connection,
                        work,
                        status="retry_wait",
                        phase="reconcile",
                        code="VALIDATION_VISIBILITY_PENDING",
                        delay=min(10, 2 ** int(job["visibility_retry_count"])),
                        extra=",visibility_retry_count=visibility_retry_count+1",
                    )
                else:
                    result = _close(connection, work, "failed", "SEARCH_VISIBILITY_TIMEOUT")
            _record(result)
            return result
    complete = len(rows) < int(job["batch_size"])
    cursor = str(job["cursor_item_id"]) if not rows else str(rows[-1]["item_id"])
    with worker_transaction(engine, work["tenant_id"]) as connection:
        result = _release(
            connection,
            work,
            status="pending",
            phase="aggregate" if complete else "reconcile",
            extra=",cursor_item_id=:cursor,verified_documents=verified_documents+:verified,"
            "max_batch_latency_ms=GREATEST(max_batch_latency_ms,:latency),"
            "visibility_retry_count=0",
            params={"cursor": cursor, "verified": len(rows), "latency": elapsed},
        )
    _record(result, verified=len(rows))
    return result


def _process_aggregate(
    engine: Engine, adapter: OpenSearch, work: dict[str, Any], job: RowMapping
) -> str:
    counts = adapter.validation_counts(UUID(str(job["generation_id"])))
    expected_lifecycle = {
        "active": int(job["expected_active"]),
        "unpublished": int(job["expected_unpublished"]),
        "tombstoned": int(job["expected_tombstoned"]),
    }
    expected_lifecycle = {key: value for key, value in expected_lifecycle.items() if value}
    extra = max(0, int(counts["total"]) - int(job["expected_documents"]))
    other_tenants = sum(
        value for key, value in counts["tenants"].items() if key != job["tenant_id"]
    )
    if extra or other_tenants:
        with worker_transaction(engine, work["tenant_id"]) as connection:
            result = _close(
                connection,
                work,
                "failed",
                "TENANT_LEAKAGE" if other_tenants else "UNEXPECTED_DOCUMENTS",
                extra=",unexpected_documents=unexpected_documents+:extra,"
                "tenant_mismatch_count=tenant_mismatch_count+:tenant",
                params={"extra": extra, "tenant": other_tenants},
            )
        _record(result, mismatches={"unexpected": extra, "tenant": other_tenants})
        return result
    from search_platform.indexing.document import generation_catalog_schema

    with worker_transaction(engine, str(job["tenant_id"])) as connection:
        schema = generation_catalog_schema(connection, str(job["tenant_id"]), job["generation_id"])
    exact = (
        counts["total"] == job["expected_documents"]
        and counts["lifecycles"] == expected_lifecycle
        and counts["tenants"]
        == ({job["tenant_id"]: job["expected_documents"]} if job["expected_documents"] else {})
        and counts["schemas"]
        == ({schema: job["expected_documents"]} if job["expected_documents"] else {})
        and counts["searchable"] == job["expected_active"]
    )
    with worker_transaction(engine, work["tenant_id"]) as connection:
        if exact:
            return _release(
                connection,
                work,
                status="pending",
                phase="query_checks",
                extra=",visibility_retry_count=0",
            )
        if int(job["visibility_retry_count"]) < 5:
            result = _release(
                connection,
                work,
                status="retry_wait",
                phase="aggregate",
                code="VALIDATION_VISIBILITY_PENDING",
                delay=min(10, 2 ** int(job["visibility_retry_count"])),
                extra=",visibility_retry_count=visibility_retry_count+1",
            )
        else:
            result = _close(connection, work, "failed", "GENERATION_COUNT_MISMATCH")
    _record(result)
    return result


def _query_samples(connection: Connection, job: RowMapping) -> list[RowMapping]:
    return list(
        connection.execute(
            text("""SELECT c.item_id,c.lifecycle,m.document#>>'{metadata,title}' AS title
              FROM platform.canonical_item c JOIN platform.item_materialization m
                USING (placement_bucket,tenant_id,item_id)
              WHERE c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
                AND m.document#>>'{metadata,title}' IS NOT NULL
              ORDER BY (c.lifecycle='active') DESC,c.item_id LIMIT 8"""),
            dict(job),
        ).mappings()
    )


def _process_query_checks(
    engine: Engine,
    adapter: OpenSearch,
    work: dict[str, Any],
    job: RowMapping,
    samples: list[RowMapping],
    active_generation: UUID | None,
) -> str:
    generation = UUID(str(job["generation_id"]))
    active = next((sample for sample in samples if sample["lifecycle"] == "active"), None)
    inactive = next((sample for sample in samples if sample["lifecycle"] != "active"), None)
    query = str(active["title"] if active is not None else "generation-validation-no-active")
    passed = failed = 0
    started = time.perf_counter()
    hits = adapter.lexical_search(generation, str(job["tenant_id"]), query, size=100)
    if active is not None and not hits:
        failed += 1
    else:
        passed += 1
    prefix = adapter.lexical_search(generation, str(job["tenant_id"]), query, size=1)
    if prefix != hits[:1]:
        failed += 1
    else:
        passed += 1
    other = adapter.lexical_search(generation, str(job["tenant_id"]) + "-validation-other", query)
    if other:
        failed += 1
    else:
        passed += 1
    if inactive is not None:
        excluded = adapter.lexical_search(
            generation, str(job["tenant_id"]), str(inactive["title"]), size=100
        )
        if any(hit["item_id"] == inactive["item_id"] for hit in excluded):
            failed += 1
        else:
            passed += 1
    if active_generation is not None:
        adapter.lexical_search(active_generation, str(job["tenant_id"]), query, size=1)
        passed += 1
    elapsed = (time.perf_counter() - started) * 1000
    with worker_transaction(engine, work["tenant_id"]) as connection:
        if failed:
            result = _close(
                connection,
                work,
                "failed",
                "QUERY_CORRECTNESS_FAILED",
                extra=",query_checks_passed=query_checks_passed+:passed,"
                "query_checks_failed=query_checks_failed+:failed,"
                "max_query_latency_ms=GREATEST(max_query_latency_ms,:latency)",
                params={"passed": passed, "failed": failed, "latency": elapsed},
            )
        else:
            result = _release(
                connection,
                work,
                status="pending",
                phase="performance",
                extra=",query_checks_passed=query_checks_passed+:passed,"
                "max_query_latency_ms=GREATEST(max_query_latency_ms,:latency)",
                params={"passed": passed, "latency": elapsed},
            )
    _record(result, query_passed=passed, query_failed=failed)
    return result


def _process_performance(
    engine: Engine, adapter: OpenSearch, work: dict[str, Any], job: RowMapping
) -> str:
    started = time.perf_counter()
    adapter.validation_counts(UUID(str(job["generation_id"])))
    elapsed = (time.perf_counter() - started) * 1000
    with worker_transaction(engine, work["tenant_id"]) as connection:
        return _release(
            connection,
            work,
            status="pending",
            phase="finalize",
            extra=",max_query_latency_ms=GREATEST(max_query_latency_ms,:latency)",
            params={"latency": elapsed},
        )


def _managed_index_contract(engine: Engine, work: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        job = (
            connection.execute(
                text("SELECT * FROM platform.generation_validation v WHERE " + OWNED), work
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
        if job is None:
            raise LeaseLost()
        if generation is None:
            raise EngineFailure("GENERATION_VALIDATION_PROVENANCE_FAILURE", True)
        try:
            _verify_plan_resource(connection, generation, job)
            compiled_index_construction._verify_plan_binding(connection, generation)
            artifact = compiled_index_construction._load_artifact(connection, generation)
        except AcceptanceError as exc:
            raise EngineFailure(exc.error.code, True) from exc
        digest = contract_digest(artifact)
        if (
            generation["state"] != "building"
            or not generation["seeding_complete"]
            or generation["version"] != job["generation_version"]
            or digest != job["index_contract_digest"]
        ):
            raise EngineFailure("GENERATION_VALIDATION_FENCE_CHANGED", True)
        return str(job["physical_index"]), construction_body(
            artifact, compiled_index_construction._ownership(generation, digest)
        )


def _plan_convergence_current(engine: Engine, work: dict[str, Any]) -> bool:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        job = (
            connection.execute(
                text("SELECT * FROM platform.generation_validation v WHERE " + OWNED), work
            )
            .mappings()
            .one_or_none()
        )
        if job is None:
            raise LeaseLost()
        proof = (
            connection.execute(
                text("""SELECT c.status,c.target_digest,c.converged_requirement_count,
              count(b.item_id) AS required,
              count(*) FILTER (WHERE b.item_id IS NOT NULL AND (p.item_id IS NULL
                OR p.projection_revision<b.required_projection_revision
                OR (p.projection_revision=b.required_projection_revision AND
                  (p.canonical_revision<b.required_canonical_revision
                    OR p.incarnation<>b.required_incarnation
                    OR p.materialization_hash<>b.required_materialization_hash)))) AS incomplete
              FROM platform.generation_catchup c
              LEFT JOIN platform.generation_rebuild_item b
                USING (placement_bucket,tenant_id,generation_id)
              LEFT JOIN LATERAL (SELECT p.* FROM platform.index_progress p
                WHERE (p.placement_bucket,p.tenant_id,p.generation_id,p.item_id)=
                  (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
                LIMIT 1) p ON true
              WHERE c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
                AND c.generation_id=:generation_id
              GROUP BY c.status,c.target_digest,c.converged_requirement_count"""),
                work,
            )
            .mappings()
            .one_or_none()
        )
        return bool(
            proof is not None
            and proof["status"] == "caught_up"
            and proof["target_digest"] == job["catchup_target_digest"]
            and int(proof["incomplete"]) == 0
            and int(proof["required"]) == int(proof["converged_requirement_count"])
        )


def process(engine: Engine, adapter: OpenSearch, work: dict[str, Any]) -> str:
    counts: RowMapping | None = None
    rows: list[RowMapping] = []
    samples: list[RowMapping] = []
    active_generation: UUID | None = None
    with worker_transaction(engine, work["tenant_id"]) as connection:
        job, terminal = _guard(connection, work)
        if terminal is not None:
            _record(terminal)
            return terminal
        assert job is not None
        phase = str(job["phase"])
        if phase == "preflight" and (
            job["generation_plan_id"] is None or job["observation_classification"] == "no_drift"
        ):
            counts = _preflight_counts(connection, job)
        elif phase == "reconcile":
            rows = _expected_page(connection, job)
        elif phase == "query_checks":
            samples = _query_samples(connection, job)
            active = connection.execute(
                text("""SELECT generation_id FROM platform.search_generation
                  WHERE tenant_id=:tenant_id AND state='active' LIMIT 1"""),
                dict(job),
            ).scalar_one_or_none()
            active_generation = None if active is None else UUID(str(active))
        elif phase == "finalize":
            if job["generation_plan_id"] is None:
                if (
                    job["verified_documents"] != job["expected_documents"]
                    or any(
                        job[field]
                        for field in (
                            "missing_documents",
                            "stale_revision_count",
                            "hash_mismatch_count",
                            "lifecycle_mismatch_count",
                            "tenant_mismatch_count",
                            "unexpected_documents",
                            "query_checks_failed",
                        )
                    )
                    or job["query_checks_passed"] < 3
                ):
                    result = _close(connection, work, "failed", "VALIDATION_EVIDENCE_INCOMPLETE")
                else:
                    result = _close(connection, work, "validated")
                _record(result)
                return result
    if job["generation_plan_id"] is not None:
        name, body = _managed_index_contract(engine, work)
        adapter.verify_compiled(name, body, require_empty=False)
        if phase == "preflight":
            if not _plan_convergence_current(engine, work):
                with worker_transaction(engine, work["tenant_id"]) as connection:
                    result = _close(
                        connection,
                        work,
                        "superseded",
                        "CONVERGENCE_EVIDENCE_INVALID",
                        extra=",index_verified_at=clock_timestamp()",
                    )
                _record(result)
                return result
            if job["observation_classification"] != "no_drift":
                status, code = (
                    ("stale", "POST_C_MUTATION_REQUIRES_CATCHUP")
                    if job["observation_classification"] == "ordinary_drift"
                    else ("superseded", "POST_C_AUTHORITY_INVALIDATION")
                )
                with worker_transaction(engine, work["tenant_id"]) as connection:
                    result = _close(
                        connection,
                        work,
                        status,
                        code,
                        extra=",index_verified_at=clock_timestamp(),"
                        "convergence_verified_at=clock_timestamp()",
                    )
                _record(result)
                return result
        if phase == "finalize":
            with worker_transaction(engine, work["tenant_id"]) as connection:
                current, terminal = _guard(connection, work)
                if terminal is not None:
                    _record(terminal)
                    return terminal
                assert current is not None
                if (
                    current["verified_documents"] != current["expected_documents"]
                    or any(
                        current[field]
                        for field in (
                            "missing_documents",
                            "stale_revision_count",
                            "hash_mismatch_count",
                            "lifecycle_mismatch_count",
                            "tenant_mismatch_count",
                            "unexpected_documents",
                            "query_checks_failed",
                        )
                    )
                    or current["query_checks_passed"] < 3
                ):
                    result = _close(connection, work, "failed", "VALIDATION_EVIDENCE_INCOMPLETE")
                else:
                    result = _close(connection, work, "validated")
            _record(result)
            return result
    if phase == "preflight":
        assert counts is not None
        return _process_preflight(engine, adapter, work, job, counts)
    if phase == "reconcile":
        return _process_reconcile(engine, adapter, work, job, rows)
    if phase == "aggregate":
        return _process_aggregate(engine, adapter, work, job)
    if phase == "query_checks":
        return _process_query_checks(engine, adapter, work, job, samples, active_generation)
    if phase == "performance":
        return _process_performance(engine, adapter, work, job)
    with worker_transaction(engine, work["tenant_id"]) as connection:
        result = _close(connection, work, "failed", "INVALID_VALIDATION_PHASE")
    _record(result)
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
