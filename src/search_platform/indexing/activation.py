"""Atomic fenced publication of a validated PostgreSQL serving generation."""

import hashlib
import json
from collections.abc import Callable
from typing import Any, NoReturn
from uuid import UUID

from opentelemetry import metrics
from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_activation import GenerationActivationResult
from search_platform.indexing.catchup import _compare
from search_platform.indexing.document import index_name
from search_platform.indexing.store import lock_tenant
from search_platform.tenancy.authentication import Claims, authenticated_transaction

_meter = metrics.get_meter("search_platform.generation_activation")
_completed = _meter.create_counter("generation_activation.completed")
_failures = _meter.create_counter("generation_activation.failures")
_conflicts = _meter.create_counter("generation_activation.conflicts")
_stale = _meter.create_counter("generation_activation.stale_validation")


def _record(outcome: str) -> None:
    try:
        if outcome == "activated":
            _completed.add(1, {"outcome": "success"})
        elif outcome == "CONFLICT":
            _conflicts.add(1)
            _failures.add(1, {"reason": outcome})
        elif outcome == "STALE_VALIDATION":
            _stale.add(1)
            _failures.add(1, {"reason": outcome})
        else:
            _failures.add(1, {"reason": outcome})
    except Exception:
        pass


def _reject(status: int, code: str, message: str) -> NoReturn:
    _record(code)
    raise AcceptanceError(status, code, message)


def _result(row: RowMapping, *, duplicate: bool = False) -> GenerationActivationResult:
    return GenerationActivationResult(
        generation_id=str(row["generation_id"]),
        state="active",
        activated_at=row["activated_at"],
        previous_generation_id=(
            None if row["previous_generation_id"] is None else str(row["previous_generation_id"])
        ),
        activation_request_id=str(row["activation_request_id"]),
        status="activated",
        duplicate=duplicate,
    )


def _boundary_hash(boundary: list[dict[str, Any]]) -> str:
    canonical = json.dumps(
        boundary, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


def _transition(connection: Connection, tenant: str, generation: UUID, actor: str) -> None:
    connection.execute(
        text("""INSERT INTO platform.generation_transition
          (placement_bucket,tenant_id,generation_id,version,state,actor)
          SELECT placement_bucket,tenant_id,generation_id,version,state,:actor
          FROM platform.search_generation
          WHERE tenant_id=:tenant AND generation_id=:generation"""),
        {"tenant": tenant, "generation": generation, "actor": actor[:128]},
    )


def activate(
    engine: Engine,
    claims: Claims,
    generation: UUID,
    activation_request_id: UUID,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> GenerationActivationResult:
    """Publish exactly one validated generation without OpenSearch I/O.

    Lock order is tenant advisory lock, a placement snapshot, ordered ownership
    scopes, generation rows, then rebuild/catch-up/validation evidence.
    """
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        placement = (
            connection.execute(
                text("""SELECT * FROM platform.resolve_generation_activation_placement(
                  :tenant,:source)"""),
                {"tenant": context.tenant_id, "source": context.source_id},
            )
            .mappings()
            .one_or_none()
        )
        if placement is None:
            _reject(
                403,
                "GENERATION_CONTROL_FORBIDDEN",
                "The source does not own the lifecycle-authoritative item scope.",
            )
        if checkpoint:
            checkpoint("before_scope_lock")
        boundary_rows = list(
            connection.execute(
                text("SELECT * FROM platform.capture_generation_rebuild_boundary(:tenant,:source)"),
                {"tenant": context.tenant_id, "source": context.source_id},
            ).mappings()
        )
        if not boundary_rows:
            _reject(
                403,
                "GENERATION_CONTROL_FORBIDDEN",
                "The source does not own the lifecycle-authoritative item scope.",
            )
        if checkpoint:
            checkpoint("after_scope_lock")

        lifecycle = connection.execute(
            text("""SELECT state FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": context.tenant_id, "generation": generation},
        ).scalar_one_or_none()
        if lifecycle == "retired":
            _reject(409, "GENERATION_RETIRED", "A retired generation cannot be activated.")

        existing_request = (
            connection.execute(
                text("""SELECT * FROM platform.generation_activation
                  WHERE tenant_id=:tenant AND activation_request_id=:request"""),
                {"tenant": context.tenant_id, "request": activation_request_id},
            )
            .mappings()
            .one_or_none()
        )
        if existing_request is not None:
            if existing_request["generation_id"] != generation:
                _reject(409, "CONFLICT", "Activation request identity targets another generation.")
            return _result(existing_request, duplicate=True)

        previous_for_candidate = (
            connection.execute(
                text("""SELECT * FROM platform.generation_activation
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if previous_for_candidate is not None:
            return _result(previous_for_candidate, duplicate=True)

        current = [
            {**dict(row), "lifecycle_allowed": row["source_id"] == context.source_id}
            for row in boundary_rows
        ]
        candidate = (
            connection.execute(
                text("""SELECT * FROM platform.search_generation
                  WHERE tenant_id=:tenant AND generation_id=:generation FOR UPDATE"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if candidate is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation not found.")
        if candidate["generation_plan_id"] is not None:
            _reject(
                409,
                "PLAN_BOUND_ACTIVATION_REQUIRED",
                "Plan-bound generations require the later plan-scoped activation stage.",
            )
        if candidate["state"] != "building":
            _reject(409, "NOT_READY", "Generation is not a non-serving building candidate.")

        evidence = (
            connection.execute(
                text("""SELECT r.status AS rebuild_status,r.generation_epoch AS rebuild_epoch,
                  r.schema_version AS rebuild_schema,r.placement_epoch AS rebuild_placement_epoch,
                  r.requested_by_source_id AS rebuild_source,
                  c.status AS catchup_status,c.generation_epoch AS catchup_epoch,
                  c.schema_version AS catchup_schema,c.placement_epoch AS catchup_placement_epoch,
                  c.requested_by_source_id AS catchup_source,c.target_boundary,
                  v.status AS validation_status,v.generation_epoch AS validation_epoch,
                  v.schema_version AS validation_schema,v.physical_index AS validation_index,
                  v.placement_epoch AS validation_placement_epoch,
                  v.requested_by_source_id AS validation_source,v.validation_boundary,
                  v.completed_at AS validation_completed_at
                  FROM platform.generation_rebuild r
                  JOIN platform.generation_catchup c
                    USING (placement_bucket,tenant_id,generation_id)
                  JOIN platform.generation_validation v
                    USING (placement_bucket,tenant_id,generation_id)
                  WHERE r.tenant_id=:tenant AND r.generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if evidence is None or evidence["rebuild_status"] != "rebuilt":
            _reject(409, "NOT_READY", "Generation baseline rebuild is incomplete.")
        if evidence["catchup_status"] != "caught_up":
            _reject(409, "NOT_READY", "Generation catch-up is incomplete.")
        if evidence["validation_status"] != "validated":
            _reject(409, "NOT_READY", "Generation validation is incomplete or failed.")

        expected_epoch = candidate["epoch"]
        expected_schema = candidate["schema_version"]
        expected_placement = placement["placement_epoch"]
        if (
            any(
                evidence[field] != expected_epoch
                for field in ("rebuild_epoch", "catchup_epoch", "validation_epoch")
            )
            or any(
                evidence[field] != expected_schema
                for field in ("rebuild_schema", "catchup_schema", "validation_schema")
            )
            or evidence["validation_index"] != candidate["physical_index"]
            or candidate["physical_index"] != index_name(generation)
            or any(
                evidence[field] != expected_placement
                for field in (
                    "rebuild_placement_epoch",
                    "catchup_placement_epoch",
                    "validation_placement_epoch",
                )
            )
            or any(
                evidence[field] != context.source_id
                for field in ("rebuild_source", "catchup_source", "validation_source")
            )
        ):
            _reject(409, "SUPERSEDED", "Generation identity or control fences changed.")

        validation_boundary = evidence["validation_boundary"]
        if validation_boundary != evidence["target_boundary"]:
            _reject(409, "SUPERSEDED", "Validation does not reference the final catch-up boundary.")
        error, changed = _compare(validation_boundary, current, context.source_id)
        if error:
            _reject(409, "SUPERSEDED", "Authority, scope, placement, or topology changed.")
        if changed:
            _reject(409, "STALE_VALIDATION", "Canonical mutations advanced after validation.")

        inconsistent = connection.execute(
            text("""SELECT 1 FROM platform.generation_rebuild_item b
              LEFT JOIN LATERAL (SELECT p.* FROM platform.index_progress p
                WHERE (p.placement_bucket,p.tenant_id,p.generation_id,p.item_id)=
                  (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
                LIMIT 1) p ON true
              WHERE b.tenant_id=:tenant AND b.generation_id=:generation
                AND (p.item_id IS NULL OR p.projection_revision<b.required_projection_revision
                  OR p.canonical_revision<b.required_canonical_revision
                  OR p.incarnation<>b.required_incarnation
                  OR p.materialization_hash<>b.required_materialization_hash)
              LIMIT 1"""),
            {"tenant": context.tenant_id, "generation": generation},
        ).scalar_one_or_none()
        if inconsistent is not None:
            _reject(409, "NOT_READY", "Required generation indexing work is inconsistent.")
        blocking = connection.execute(
            text("""SELECT 1 FROM platform.index_work w
              LEFT JOIN LATERAL (SELECT p.* FROM platform.index_progress p
                WHERE (p.placement_bucket,p.tenant_id,p.generation_id,p.item_id)=
                  (w.placement_bucket,w.tenant_id,w.generation_id,w.item_id)
                LIMIT 1) p ON true
              WHERE w.tenant_id=:tenant AND w.generation_id=:generation
                AND w.state='quarantined'
                AND (p.item_id IS NULL OR p.projection_revision<w.projection_revision)
              LIMIT 1"""),
            {"tenant": context.tenant_id, "generation": generation},
        ).scalar_one_or_none()
        if blocking is not None:
            _reject(409, "NOT_READY", "Blocking quarantined indexing work exists.")

        active = (
            connection.execute(
                text("""SELECT * FROM platform.search_generation
                  WHERE tenant_id=:tenant AND state='active' FOR UPDATE"""),
                {"tenant": context.tenant_id},
            )
            .mappings()
            .one_or_none()
        )
        if (
            active is not None
            and active["generation_id"] != generation
            and active["activated_at"] is not None
            and active["activated_at"] > evidence["validation_completed_at"]
        ):
            _reject(409, "CONFLICT", "Serving generation changed after candidate validation.")

        actor = f"source:{context.source_id}"
        previous_id = None if active is None else UUID(str(active["generation_id"]))
        previous_epoch = None if active is None else int(active["epoch"])
        if active is not None:
            assert previous_id is not None
            connection.execute(
                text("""UPDATE platform.search_generation
                  SET state='retained',version=version+1,retained_at=clock_timestamp()
                  WHERE tenant_id=:tenant AND generation_id=:generation AND state='active'"""),
                {"tenant": context.tenant_id, "generation": previous_id},
            )
            _transition(connection, context.tenant_id, previous_id, actor)
        activated = connection.execute(
            text("""UPDATE platform.search_generation
                  SET state='active',version=version+1,activated_at=clock_timestamp()
                  WHERE tenant_id=:tenant AND generation_id=:generation AND state='building'
                  RETURNING activated_at"""),
            {"tenant": context.tenant_id, "generation": generation},
        ).scalar_one_or_none()
        if activated is None:
            _reject(409, "CONFLICT", "Candidate generation changed during activation.")
        _transition(connection, context.tenant_id, generation, actor)
        row = (
            connection.execute(
                text("""INSERT INTO platform.generation_activation
                  (placement_bucket,tenant_id,activation_request_id,generation_id,
                   previous_generation_id,generation_epoch,previous_generation_epoch,
                   validation_completed_at,validation_boundary_hash,
                   requested_by_source_id,actor,activated_at)
                  VALUES (:bucket,:tenant,:request,:generation,:previous,:generation_epoch,
                    :previous_epoch,:validated_at,:boundary_hash,:source,:actor,:activated_at)
                  RETURNING *"""),
                {
                    "bucket": placement["placement_bucket"],
                    "tenant": context.tenant_id,
                    "request": activation_request_id,
                    "generation": generation,
                    "previous": previous_id,
                    "generation_epoch": expected_epoch,
                    "previous_epoch": previous_epoch,
                    "validated_at": evidence["validation_completed_at"],
                    "boundary_hash": _boundary_hash(validation_boundary),
                    "source": context.source_id,
                    "actor": actor,
                    "activated_at": activated,
                },
            )
            .mappings()
            .one()
        )
        if checkpoint:
            checkpoint("before_commit")
        result = _result(row)
    _record("activated")
    return result
