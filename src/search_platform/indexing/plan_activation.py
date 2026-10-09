"""Leased, plan-bound publication of one still-applicable validated generation."""

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.configuration import compiled_index_construction, serving_baseline
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_activation import PlanGenerationActivationStatus
from search_platform.indexing import attempts as recovery_attempts
from search_platform.indexing.catchup import _snapshot
from search_platform.indexing.compiled_index import construction_body, contract_digest
from search_platform.indexing.rebuild import _baseline_digest, _require_controller
from search_platform.indexing.store import lock_tenant
from search_platform.indexing.validation import (
    BOUNDARY_FIELDS,
    _boundary_digest,
    _clean_boundary,
    _request_boundary,
    _verify_plan_resource,
)
from search_platform.infrastructure.tracing import workflow
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.tenancy.authentication import Claims, authenticated_transaction

OWNED = """a.placement_bucket=:placement_bucket AND a.tenant_id=:tenant_id
  AND a.generation_activation_id=:generation_activation_id
  AND a.status='activating' AND a.lease_token=:lease_token
  AND a.lease_until>clock_timestamp()"""


def _status(
    row: RowMapping | dict[str, Any], duplicate: bool = False
) -> PlanGenerationActivationStatus:
    return PlanGenerationActivationStatus(
        attempt_number=row["attempt_number"],
        supersedes_id=row["supersedes_id"],
        is_current=row["is_current"],
        generation_activation_id=str(row["generation_activation_id"]),
        tenant_id=row["tenant_id"],
        generation_id=str(row["generation_id"]),
        generation_plan_id=row["generation_plan_id"],
        activation_id=row["activation_intent_id"],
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
        validation_id=str(row["validation_id"]),
        observation_digest=row["observation_digest"],
        validation_completed_at=row["validation_completed_at"],
        expected_serving_fence=row["expected_serving_fence"],
        previous_generation_id=(
            None if row["previous_generation_id"] is None else str(row["previous_generation_id"])
        ),
        previous_generation_version=row["previous_generation_version"],
        previous_generation_epoch=row["previous_generation_epoch"],
        status=row["status"],
        attempts=row["attempts"],
        next_attempt_at=row["next_attempt_at"],
        last_error_code=row["last_error_code"],
        serving_generation_version=row["serving_generation_version"],
        requested_principal_id=row["requested_principal_id"],
        requested_source_id=row["requested_source_id"],
        requested_request_id=row["requested_request_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        activated_at=row["activated_at"],
        duplicate=duplicate,
    )


def _resources(
    connection: Connection, generation: RowMapping | dict[str, Any]
) -> tuple[RowMapping | None, RowMapping | None, RowMapping | None, RowMapping | None]:
    params = {"tenant": generation["tenant_id"], "generation": generation["generation_id"]}
    construction = (
        connection.execute(
            text("""SELECT * FROM platform.generation_index_construction
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            params,
        )
        .mappings()
        .one_or_none()
    )
    rebuild = (
        connection.execute(
            text("""SELECT * FROM platform.generation_rebuild
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            params,
        )
        .mappings()
        .one_or_none()
    )
    catchup = (
        connection.execute(
            text("""SELECT * FROM platform.generation_catchup
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            params,
        )
        .mappings()
        .one_or_none()
    )
    validation = (
        connection.execute(
            text("""SELECT * FROM platform.generation_validation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            params,
        )
        .mappings()
        .one_or_none()
    )
    return construction, rebuild, catchup, validation


def _require_passed(validation: RowMapping | None) -> RowMapping:
    if validation is None:
        raise AcceptanceError(
            409, "GENERATION_VALIDATION_REQUIRED", "Plan-bound validation was not found."
        )
    if validation["status"] != "validated" or validation["readiness_result"] != "passed":
        raise AcceptanceError(
            409,
            "GENERATION_VALIDATION_NOT_PASSED",
            "Only a completed, passed plan-bound validation can authorize activation.",
        )
    return validation


def _current_boundary(
    connection: Connection, tenant: str, source: str, *, worker: bool
) -> list[dict[str, Any]]:
    if worker:
        rows = [entry for entry in _snapshot(connection, tenant)]
        return sorted(
            [{field: entry[field] for field in BOUNDARY_FIELDS} for entry in rows],
            key=lambda entry: (str(entry["source_id"]), str(entry["scope_id"])),
        )
    return _request_boundary(connection, tenant, source)


def _prove(
    connection: Connection,
    generation: RowMapping | dict[str, Any],
    source: str,
    *,
    worker: bool,
    current_boundary: list[dict[str, Any]] | None = None,
) -> tuple[RowMapping, RowMapping, RowMapping, RowMapping, dict[str, Any]]:
    construction, rebuild, catchup, raw_validation = _resources(connection, generation)
    validation = _require_passed(raw_validation)
    if catchup is None or validation["catchup_id"] != catchup["catchup_id"]:
        raise AcceptanceError(
            409,
            "CATCHUP_ATTEMPT_STALE",
            "Validation does not authorize the current catch-up attempt.",
        )
    _verify_plan_resource(connection, generation, validation)
    artifact = compiled_index_construction._load_artifact(connection, generation)
    digest = contract_digest(artifact)
    if (
        generation["state"] != "building"
        or not generation["seeding_complete"]
        or construction is None
        or construction["status"] != "completed"
        or construction["verified_at"] is None
        or construction["generation_plan_id"] != generation["generation_plan_id"]
        or construction["physical_index"] != generation["physical_index"]
        or construction["index_contract_digest"] != digest
        or rebuild is None
        or rebuild["status"] != "rebuilt"
        or rebuild["completed_at"] is None
        or rebuild["generation_plan_id"] != generation["generation_plan_id"]
        or rebuild["physical_index"] != generation["physical_index"]
        or rebuild["generation_version"] != generation["version"]
        or rebuild["generation_epoch"] != generation["epoch"]
        or rebuild["index_contract_digest"] != digest
        or rebuild["baseline_digest"]
        != _baseline_digest(list(rebuild["boundary"]), str(rebuild["baseline_item_upper_bound"]))
        or catchup is None
        or catchup["status"] != "caught_up"
        or catchup["completed_at"] is None
        or catchup["index_verified_at"] is None
        or catchup["generation_plan_id"] != generation["generation_plan_id"]
        or catchup["physical_index"] != generation["physical_index"]
        or catchup["generation_version"] != generation["version"]
        or catchup["generation_epoch"] != generation["epoch"]
        or catchup["index_contract_digest"] != digest
        or catchup["rebuild_baseline_digest"] != rebuild["baseline_digest"]
        or catchup["starting_boundary"] != rebuild["boundary"]
        or catchup["target_digest"] != _boundary_digest(list(catchup["target_boundary"]))
    ):
        raise AcceptanceError(
            500,
            "GENERATION_ACTIVATION_PROVENANCE_FAILURE",
            "Generation construction, index, rebuild, catch-up, or validation provenance failed.",
        )
    current = (
        current_boundary
        if current_boundary is not None
        else _current_boundary(connection, generation["tenant_id"], source, worker=worker)
    )
    if _clean_boundary(list(validation["validation_boundary"])) != current:
        raise AcceptanceError(
            409,
            "GENERATION_VALIDATION_STALE",
            "Validation observation D is no longer current.",
        )
    plan = (
        connection.execute(
            text("""SELECT * FROM platform.generation_plan
              WHERE tenant_id=:tenant AND plan_id=:plan"""),
            {"tenant": generation["tenant_id"], "plan": generation["generation_plan_id"]},
        )
        .mappings()
        .one()
    )
    fence, _ = serving_baseline.serving_fence(connection, generation["tenant_id"])
    if fence != plan["serving_fence"] or fence != validation["serving_fence"]:
        raise AcceptanceError(
            409,
            "GENERATION_SERVING_FENCE_STALE",
            "The canonical serving generation changed after this plan was authorized.",
        )
    assert construction is not None and rebuild is not None and catchup is not None
    return (
        construction,
        rebuild,
        catchup,
        validation,
        {
            "artifact": artifact,
            "contract_digest": digest,
            "serving_fence": fence,
        },
    )


def request(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
    request_id: str,
    *,
    generation_activation_id: UUID | None = None,
    supersedes_id: UUID | None = None,
    validation_id: UUID | None = None,
) -> PlanGenerationActivationStatus:
    """Create one durable attempt only after re-proving passed D and serving fences."""
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        generation = compiled_index_construction._generation_for_plan(
            connection, context.tenant_id, registry_id, activation_id, plan_id
        )
        _require_controller(connection, context.tenant_id, context.source_id, lock=True)
        identity_clause = (
            "generation_activation_id=:identity"
            if generation_activation_id
            else "generation_plan_id=:plan AND attempt_number=1"
        )
        existing = (
            connection.execute(
                text(
                    "SELECT * FROM platform.plan_generation_activation_attempt WHERE tenant_id=:tenant AND "
                    + identity_clause
                ),
                {
                    "tenant": context.tenant_id,
                    "plan": plan_id,
                    "identity": generation_activation_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if existing["generation_plan_id"] != plan_id or (
                generation_activation_id is not None
                and (
                    existing["supersedes_id"] != supersedes_id
                    or existing["validation_id"] != validation_id
                )
            ):
                raise AcceptanceError(
                    409, "IDEMPOTENCY_CONFLICT", "Activation attempt identity conflicts."
                )
            return _status(existing, True)
        previous = (
            connection.execute(
                text(
                    "SELECT * FROM platform.plan_generation_activation WHERE tenant_id=:tenant AND generation_plan_id=:plan"
                ),
                {"tenant": context.tenant_id, "plan": plan_id},
            )
            .mappings()
            .one_or_none()
        )
        if (previous is None and supersedes_id is not None) or (
            previous is not None
            and (
                previous["generation_activation_id"] != supersedes_id
                or previous["status"] not in ("invalidated", "failed")
            )
        ):
            raise AcceptanceError(
                409,
                "ACTIVATION_PREDECESSOR_CONFLICT",
                "Activation requires an exact failed or invalidated predecessor.",
            )
        _, rebuild, catchup, validation, proof = _prove(
            connection, generation, context.source_id, worker=False
        )
        if validation_id is not None and validation["validation_id"] != validation_id:
            raise AcceptanceError(
                409,
                "VALIDATION_ATTEMPT_STALE",
                "Activation must use the current validation attempt.",
            )
        if previous is not None:
            if previous["validation_id"] == validation["validation_id"]:
                raise AcceptanceError(
                    409,
                    "FRESH_VALIDATION_REQUIRED",
                    "Revalidate before retrying an invalidated activation.",
                )
            connection.execute(
                text(
                    "UPDATE platform.plan_generation_activation_attempt SET is_current=false WHERE tenant_id=:tenant AND generation_activation_id=:identity"
                ),
                {"tenant": context.tenant_id, "identity": previous["generation_activation_id"]},
            )
        active = serving_baseline.current_generation(connection, context.tenant_id)
        row = (
            connection.execute(
                text("""INSERT INTO platform.plan_generation_activation
                  (placement_bucket,tenant_id,generation_activation_id,generation_id,
                   generation_plan_id,activation_intent_id,registry_id,registry_revision,
                   compilation_id,compiled_semantic_digest,physical_index,generation_version,
                   generation_epoch,schema_version,index_contract_digest,
                   rebuild_baseline_digest,catchup_target_digest,validation_id,
                   observation_digest,validation_completed_at,expected_serving_fence,
                   previous_generation_id,previous_generation_version,
                   previous_generation_epoch,previous_generation_activated_at,
                   requested_principal_id,requested_source_id,requested_request_id,supersedes_id)
                  VALUES (:bucket,:tenant,:activation_resource,:generation,:plan,
                    :activation_intent,:registry,:registry_revision,:compilation,
                    :compiled_digest,:physical,:generation_version,:generation_epoch,:schema,
                    :contract_digest,:baseline_digest,:target_digest,:validation,
                    :observation_digest,:validation_completed_at,:serving_fence,
                    :previous_generation,:previous_version,:previous_epoch,
                    :previous_activated_at,:principal,:source,:request,:supersedes_id) RETURNING *"""),
                {
                    "bucket": generation["placement_bucket"],
                    "tenant": context.tenant_id,
                    "activation_resource": generation_activation_id or uuid4(),
                    "generation": generation["generation_id"],
                    "plan": plan_id,
                    "activation_intent": activation_id,
                    "registry": registry_id,
                    "registry_revision": generation["target_registry_revision"],
                    "compilation": generation["compilation_id"],
                    "compiled_digest": generation["compiled_semantic_digest"],
                    "physical": generation["physical_index"],
                    "generation_version": generation["version"],
                    "generation_epoch": generation["epoch"],
                    "schema": generation["schema_version"],
                    "contract_digest": proof["contract_digest"],
                    "baseline_digest": rebuild["baseline_digest"],
                    "target_digest": catchup["target_digest"],
                    "validation": validation["validation_id"],
                    "observation_digest": validation["observation_digest"],
                    "validation_completed_at": validation["completed_at"],
                    "serving_fence": proof["serving_fence"],
                    "previous_generation": None if active is None else active["generation_id"],
                    "previous_version": None if active is None else active["version"],
                    "previous_epoch": None if active is None else active["epoch"],
                    "previous_activated_at": None if active is None else active["activated_at"],
                    "principal": claims.sub,
                    "source": context.source_id,
                    "request": request_id,
                    "supersedes_id": supersedes_id,
                },
            )
            .mappings()
            .one()
        )
        return _status(row)


def read(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
    *,
    generation_activation_id: UUID | None = None,
) -> PlanGenerationActivationStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        generation = compiled_index_construction._generation_for_plan(
            connection, context.tenant_id, registry_id, activation_id, plan_id
        )
        _require_controller(connection, context.tenant_id, context.source_id)
        row = (
            connection.execute(
                text("""SELECT * FROM platform.plan_generation_activation_attempt
                  WHERE tenant_id=:tenant AND generation_plan_id=:plan
                    AND generation_id=:generation AND (CAST(:identity AS uuid) IS NULL AND is_current OR generation_activation_id=CAST(:identity AS uuid))"""),
                {
                    "tenant": context.tenant_id,
                    "plan": plan_id,
                    "generation": generation["generation_id"],
                    "identity": generation_activation_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation activation not found.")
        return _status(row)


def claim(engine: Engine, tenant: str, worker: str, lease: int = 30) -> dict[str, Any] | None:
    if not 1 <= lease <= 300:
        raise ValueError("Invalid lease duration")
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
                  SELECT placement_bucket,tenant_id,generation_activation_id
                  FROM platform.plan_generation_activation WHERE tenant_id=:tenant
                    AND ((status IN ('pending','retry_wait')
                          AND next_attempt_at<=clock_timestamp())
                      OR (status='activating' AND lease_until<=clock_timestamp()))
                  ORDER BY next_attempt_at,created_at,generation_activation_id
                  FOR UPDATE SKIP LOCKED LIMIT 1)
                  UPDATE platform.plan_generation_activation a
                  SET status='activating',worker_id=:worker,lease_token=:token,
                    lease_until=clock_timestamp()+:lease*interval '1 second',
                    attempts=a.attempts+1,last_error_code=NULL,updated_at=clock_timestamp()
                  FROM candidate c WHERE
                    (a.placement_bucket,a.tenant_id,a.generation_activation_id)=
                    (c.placement_bucket,c.tenant_id,c.generation_activation_id)
                  RETURNING a.*"""),
                {"tenant": tenant, "worker": worker, "token": uuid4(), "lease": lease},
            )
            .mappings()
            .one_or_none()
        )
    return None if row is None else dict(row)


def _owned_job(connection: Connection, work: dict[str, Any]) -> RowMapping:
    row = (
        connection.execute(
            text(
                "SELECT * FROM platform.plan_generation_activation a WHERE " + OWNED + " FOR UPDATE"
            ),
            work,
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise LeaseLost()
    return row


def _close(
    connection: Connection,
    work: dict[str, Any],
    status: str,
    code: str,
) -> str:
    changed = connection.execute(
        text(
            """UPDATE platform.plan_generation_activation a
          SET status=:status,last_error_code=:code,worker_id=NULL,lease_token=NULL,
            lease_until=NULL,updated_at=clock_timestamp()
          WHERE """
            + OWNED
            + " RETURNING status"
        ),
        {**work, "status": status, "code": code[:64]},
    ).scalar_one_or_none()
    if changed is None:
        raise LeaseLost()
    return str(changed)


def _worker_generation(connection: Connection, job: RowMapping) -> RowMapping:
    generation = (
        connection.execute(
            text("""SELECT * FROM platform.search_generation
              WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id
                AND generation_id=:generation_id FOR UPDATE"""),
            dict(job),
        )
        .mappings()
        .one_or_none()
    )
    if generation is None:
        raise AcceptanceError(500, "GENERATION_MISSING", "Activation generation is missing.")
    return generation


def _worker_proof(
    connection: Connection, work: dict[str, Any]
) -> tuple[RowMapping, RowMapping, dict[str, Any]]:
    lock_tenant(connection, work["tenant_id"])
    current = _current_boundary(connection, work["tenant_id"], "", worker=True)
    job = _owned_job(connection, work)
    generation = _worker_generation(connection, job)
    if not recovery_attempts.actor_current(
        connection, job["tenant_id"], job["requested_source_id"], job["requested_principal_id"]
    ):
        raise AcceptanceError(
            409, "GENERATION_CONTROL_STALE", "The activation controller is no longer authoritative."
        )
    _, _, _, validation, proof = _prove(
        connection,
        generation,
        str(job["requested_source_id"]),
        worker=True,
        current_boundary=current,
    )
    immutable_pairs = (
        ("generation_plan_id", "generation_plan_id"),
        ("activation_intent_id", "activation_id"),
        ("registry_id", "registry_id"),
        ("registry_revision", "target_registry_revision"),
        ("compilation_id", "compilation_id"),
        ("compiled_semantic_digest", "compiled_semantic_digest"),
        ("physical_index", "physical_index"),
        ("generation_version", "version"),
        ("generation_epoch", "epoch"),
        ("schema_version", "schema_version"),
    )
    if (
        any(job[left] != generation[right] for left, right in immutable_pairs)
        or job["validation_id"] != validation["validation_id"]
        or job["observation_digest"] != validation["observation_digest"]
        or job["index_contract_digest"] != proof["contract_digest"]
        or job["expected_serving_fence"] != proof["serving_fence"]
    ):
        raise AcceptanceError(
            500, "GENERATION_ACTIVATION_EVIDENCE_FAILURE", "Activation evidence integrity failed."
        )
    return job, generation, proof


@workflow("generation.activation", transition=True)
def process(engine: Engine, adapter: Any, work: dict[str, Any]) -> str:
    """Verify the exact index, then atomically swap PostgreSQL lifecycle state."""
    try:
        with worker_transaction(engine, work["tenant_id"]) as connection:
            job, generation, proof = _worker_proof(connection, work)
            name = str(generation["physical_index"])
            body = construction_body(
                proof["artifact"],
                compiled_index_construction._ownership(generation, proof["contract_digest"]),
            )
        adapter.verify_compiled(name, body, require_empty=False)
        with worker_transaction(engine, work["tenant_id"]) as connection:
            job, generation, _ = _worker_proof(connection, work)
            actor = f"source:{job['requested_source_id']}"
            previous = None
            if job["previous_generation_id"] is not None:
                previous = (
                    connection.execute(
                        text("""UPDATE platform.search_generation SET state='retained',
                          version=version+1,retained_at=clock_timestamp()
                          WHERE tenant_id=:tenant_id AND generation_id=:previous
                            AND state='active' AND version=:previous_version
                            AND epoch=:previous_epoch AND activated_at=:previous_activated_at
                          RETURNING *"""),
                        {
                            **dict(job),
                            "previous": job["previous_generation_id"],
                            "previous_version": job["previous_generation_version"],
                            "previous_epoch": job["previous_generation_epoch"],
                            "previous_activated_at": job["previous_generation_activated_at"],
                        },
                    )
                    .mappings()
                    .one_or_none()
                )
                if previous is None:
                    raise AcceptanceError(
                        409,
                        "GENERATION_SERVING_FENCE_STALE",
                        "Previous serving generation changed.",
                    )
                connection.execute(
                    text("""INSERT INTO platform.generation_transition
                      (placement_bucket,tenant_id,generation_id,version,state,actor)
                      VALUES (:placement_bucket,:tenant_id,:generation_id,:version,:state,:actor)"""),
                    {**dict(previous), "actor": actor[:128]},
                )
            activated = (
                connection.execute(
                    text("""UPDATE platform.search_generation SET state='active',
                      version=version+1,activated_at=clock_timestamp()
                      WHERE tenant_id=:tenant_id AND generation_id=:generation_id
                        AND state='building' AND version=:generation_version
                        AND epoch=:generation_epoch
                      RETURNING *"""),
                    dict(job),
                )
                .mappings()
                .one_or_none()
            )
            if activated is None:
                raise AcceptanceError(
                    409, "GENERATION_FENCE_CHANGED", "Candidate generation changed."
                )
            connection.execute(
                text("""INSERT INTO platform.generation_transition
                  (placement_bucket,tenant_id,generation_id,version,state,actor)
                  VALUES (:placement_bucket,:tenant_id,:generation_id,:version,:state,:actor)"""),
                {**dict(activated), "actor": actor[:128]},
            )
            changed = connection.execute(
                text(
                    """UPDATE platform.plan_generation_activation a SET status='active',
                  serving_generation_version=:serving_version,
                  activated_at=:activated_at,updated_at=clock_timestamp(),last_error_code=NULL,
                  worker_id=NULL,lease_token=NULL,lease_until=NULL
                  WHERE """
                    + OWNED
                    + " RETURNING status"
                ),
                {
                    **work,
                    "serving_version": activated["version"],
                    "activated_at": activated["activated_at"],
                },
            ).scalar_one_or_none()
            if changed is None:
                raise LeaseLost()
            return str(changed)
    except AcceptanceError as exc:
        status = "failed" if exc.status >= 500 else "invalidated"
        with worker_transaction(engine, work["tenant_id"]) as connection:
            return _close(connection, work, status, exc.error.code)


def retry(engine: Engine, work: dict[str, Any], code: str, *, terminal: bool = False) -> bool:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        if terminal:
            _close(connection, work, "failed", code)
        else:
            changed = connection.execute(
                text(
                    """UPDATE platform.plan_generation_activation a
                  SET status='retry_wait',last_error_code=:code,
                    next_attempt_at=clock_timestamp()+:delay*interval '1 second',
                    worker_id=NULL,lease_token=NULL,lease_until=NULL,
                    updated_at=clock_timestamp()
                  WHERE """
                    + OWNED
                    + " RETURNING status"
                ),
                {
                    **work,
                    "code": code[:64],
                    "delay": min(300, 2 ** min(int(work["attempts"]), 8)),
                },
            ).scalar_one_or_none()
            if changed is None:
                raise LeaseLost()
    return True
