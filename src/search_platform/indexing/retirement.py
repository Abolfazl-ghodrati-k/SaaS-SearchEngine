"""One PostgreSQL commit removes serving eligibility without touching OpenSearch."""

import json
from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, RowMapping, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from search_platform.configuration import serving_baseline
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_retirement import GenerationRetirementStatus
from search_platform.indexing.rebuild import _require_controller
from search_platform.indexing.store import lock_tenant
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def _status(row: RowMapping, duplicate: bool = False) -> GenerationRetirementStatus:
    fields = GenerationRetirementStatus.model_fields.keys() - {"duplicate", "status"}
    value: dict[str, Any] = {field: row[field] for field in fields}
    for field in ("retirement_id", "generation_id", "source_generation_id"):
        if value[field] is not None:
            value[field] = str(value[field])
    return GenerationRetirementStatus(**value, duplicate=duplicate)


def request(
    engine: Engine,
    claims: Claims,
    generation_id: UUID,
    retirement_id: UUID,
    request_id: str,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> GenerationRetirementStatus:
    """Intent, lifecycle CAS, cancellation and audit are a single durability unit."""
    try:
        with authenticated_transaction(engine, claims) as (connection, context):
            lock_tenant(connection, context.tenant_id)
            _require_controller(connection, context.tenant_id, context.source_id, lock=True)
            params = {"tenant": context.tenant_id, "generation": generation_id}
            existing = (
                connection.execute(
                    text("""SELECT * FROM platform.generation_retirement
                      WHERE tenant_id=:tenant
                        AND (generation_id=:generation OR retirement_id=:retirement)"""),
                    {**params, "retirement": retirement_id},
                )
                .mappings()
                .all()
            )
            if existing:
                if len(existing) != 1 or any(
                    existing[0][field] != expected
                    for field, expected in (
                        ("generation_id", generation_id),
                        ("retirement_id", retirement_id),
                    )
                ):
                    raise AcceptanceError(
                        409, "IDEMPOTENCY_CONFLICT", "Retirement identity or target already used."
                    )
                return _status(existing[0], True)
            boundary = list(
                connection.execute(
                    text(
                        "SELECT * FROM platform.capture_generation_rebuild_boundary(:tenant,:source)"
                    ),
                    {"tenant": context.tenant_id, "source": context.source_id},
                ).mappings()
            )
            target = (
                connection.execute(
                    text("""SELECT * FROM platform.search_generation
                      WHERE tenant_id=:tenant AND generation_id=:generation FOR UPDATE"""),
                    params,
                )
                .mappings()
                .one_or_none()
            )
            if target is None:
                raise AcceptanceError(404, "GENERATION_NOT_FOUND", "Generation was not found.")
            if target["state"] == "active":
                raise AcceptanceError(
                    409, "GENERATION_ALREADY_ACTIVE", "The serving generation cannot be retired."
                )
            if target["state"] == "retired":
                raise AcceptanceError(
                    409,
                    "GENERATION_ALREADY_RETIRED",
                    "Generation already retired without this intent.",
                )
            if target["state"] != "retained":
                raise AcceptanceError(
                    409, "GENERATION_NOT_RETAINED", "Retirement requires a retained generation."
                )
            source = connection.execute(
                text("""SELECT to_jsonb(g) FROM platform.search_generation g
                  WHERE tenant_id=:tenant AND state='active' FOR UPDATE"""),
                {"tenant": context.tenant_id},
            ).scalar_one_or_none()
            fence, _ = serving_baseline.serving_fence(connection, context.tenant_id)
            if checkpoint:
                checkpoint("before_commit")
            connection.execute(
                text("""SELECT platform.commit_generation_retirement(
                  :tenant,:source,:principal,:request,:retirement,:generation,:version,:epoch,
                  CAST(:source_snapshot AS jsonb),CAST(:boundary AS jsonb),:fence)"""),
                {
                    **params,
                    "source": context.source_id,
                    "principal": claims.sub,
                    "request": request_id,
                    "retirement": retirement_id,
                    "version": target["version"],
                    "epoch": target["epoch"],
                    "source_snapshot": None if source is None else json.dumps(source),
                    "boundary": json.dumps([dict(row) for row in boundary]),
                    "fence": fence,
                },
            )
            if checkpoint:
                checkpoint("after_effects")
            result = (
                connection.execute(
                    text("""SELECT * FROM platform.generation_retirement
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                    params,
                )
                .mappings()
                .one()
            )
            return _status(result)
    except IntegrityError as exc:
        if str(exc.orig).splitlines()[0] == "GENERATION_SEARCH_PINNED":
            raise AcceptanceError(
                409,
                "GENERATION_SEARCH_PINNED",
                "Valid indexed search work still uses this generation.",
            ) from exc
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise AcceptanceError(
                409, "IDEMPOTENCY_CONFLICT", "Retirement identity or target already used."
            ) from exc
        raise
    except DBAPIError as exc:
        for code in (
            "RETIREMENT_CONTROL_FORBIDDEN",
            "RETIREMENT_AUTHORITY_STALE",
            "RETIREMENT_SERVING_FENCE_STALE",
        ):
            if str(exc.orig).splitlines()[0] == code:
                raise AcceptanceError(
                    409, code, "Retirement authority or serving fence changed."
                ) from exc
        raise


def read(engine: Engine, claims: Claims, generation_id: UUID) -> GenerationRetirementStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        _require_controller(connection, context.tenant_id, context.source_id)
        row = (
            connection.execute(
                text("""SELECT * FROM platform.generation_retirement
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation retirement not found.")
        return _status(row)
