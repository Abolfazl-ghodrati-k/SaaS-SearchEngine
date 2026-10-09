"""Atomic managed abandonment; physical reclamation is delegated to cleanup."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import Engine, RowMapping, text
from sqlalchemy.exc import DBAPIError

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_abandonment import (
    GenerationAbandonmentRequest,
    GenerationAbandonmentStatus,
)
from search_platform.indexing.rebuild import _require_controller
from search_platform.indexing.store import lock_tenant
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def _status(row: RowMapping, duplicate: bool = False) -> GenerationAbandonmentStatus:
    values = {
        key: row[key] for key in GenerationAbandonmentStatus.model_fields if key != "duplicate"
    }
    return GenerationAbandonmentStatus(**values, duplicate=duplicate)


def request(
    engine: Engine,
    claims: Claims,
    generation: UUID,
    body: GenerationAbandonmentRequest,
    request_id: str,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> GenerationAbandonmentStatus:
    try:
        with authenticated_transaction(engine, claims) as (connection, context):
            lock_tenant(connection, context.tenant_id)
            _require_controller(connection, context.tenant_id, context.source_id, lock=True)
            params = {
                "tenant": context.tenant_id,
                "generation": generation,
                "identity": body.abandonment_id,
            }
            existing = (
                connection.execute(
                    text("""SELECT * FROM platform.generation_abandonment
              WHERE tenant_id=:tenant AND (generation_id=:generation OR abandonment_id=:identity)"""),
                    params,
                )
                .mappings()
                .all()
            )
            if existing:
                if (
                    len(existing) != 1
                    or existing[0]["generation_id"] != generation
                    or existing[0]["abandonment_id"] != body.abandonment_id
                    or existing[0]["reason"] != body.reason
                ):
                    raise AcceptanceError(
                        409, "IDEMPOTENCY_CONFLICT", "Abandonment identity or request conflicts."
                    )
                return _status(existing[0], True)
            target = connection.execute(
                text(
                    "SELECT state FROM platform.search_generation WHERE tenant_id=:tenant AND generation_id=:generation"
                ),
                params,
            ).scalar_one_or_none()
            if target is None:
                raise AcceptanceError(404, "GENERATION_NOT_FOUND", "Generation was not found.")
            if target not in ("creating", "building"):
                raise AcceptanceError(
                    409,
                    "ABANDONMENT_NOT_ELIGIBLE",
                    "Abandonment requires a never-served generation.",
                )
            connection.execute(
                text("""SELECT platform.commit_generation_abandonment(
              :tenant,:source,:principal,:request,:generation,:identity,:reason)"""),
                {
                    **params,
                    "source": context.source_id,
                    "principal": claims.sub,
                    "request": request_id,
                    "reason": body.reason,
                },
            )
            if checkpoint:
                checkpoint("before_commit")
            row = (
                connection.execute(
                    text(
                        "SELECT * FROM platform.generation_abandonment WHERE tenant_id=:tenant AND generation_id=:generation"
                    ),
                    params,
                )
                .mappings()
                .one()
            )
        if checkpoint:
            checkpoint("after_commit")
        return _status(row)
    except DBAPIError as exc:
        message = str(exc.orig)
        for code in (
            "ABANDONMENT_CONTROL_FORBIDDEN",
            "ABANDONMENT_NOT_ELIGIBLE",
            "ABANDONMENT_TRANSITION_IN_PROGRESS",
            "ABANDONMENT_WORKERS_AUTHORITATIVE",
        ):
            if code in message:
                raise AcceptanceError(
                    409, code, "Generation authority prevents abandonment."
                ) from exc
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise AcceptanceError(
                409, "IDEMPOTENCY_CONFLICT", "Abandonment identity already used."
            ) from exc
        raise


def read(engine: Engine, claims: Claims, generation: UUID) -> GenerationAbandonmentStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        _require_controller(connection, context.tenant_id, context.source_id)
        row = (
            connection.execute(
                text(
                    "SELECT * FROM platform.generation_abandonment WHERE tenant_id=:tenant AND generation_id=:generation"
                ),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Abandonment was not found.")
        return _status(row)
