"""Current execution authority for separate, immutable generation attempts."""

from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, RowMapping, text

from search_platform.configuration import compiled_index_construction, serving_baseline
from search_platform.contracts.errors import AcceptanceError

Kind = Literal["catchup", "validation"]


def applicable(connection: Connection, generation: RowMapping | dict[str, Any]) -> str:
    compiled_index_construction._verify_plan_binding(connection, generation)
    fence, _ = serving_baseline.serving_fence(connection, generation["tenant_id"])
    plan = connection.execute(
        text(
            "SELECT serving_fence FROM platform.generation_plan WHERE tenant_id=:tenant AND plan_id=:plan"
        ),
        {"tenant": generation["tenant_id"], "plan": generation["generation_plan_id"]},
    ).scalar_one()
    if fence != plan:
        raise AcceptanceError(
            409, "GENERATION_SERVING_FENCE_STALE", "The original plan's serving authority changed."
        )
    if generation["state"] != "building":
        raise AcceptanceError(
            409,
            "GENERATION_RECOVERY_INELIGIBLE",
            "Recovery requires a building, never-served generation.",
        )
    active_operation = connection.execute(
        text("""SELECT 1 FROM platform.plan_generation_activation WHERE tenant_id=:tenant
          AND generation_id=:generation AND status IN ('pending','activating','retry_wait','active')"""),
        {"tenant": generation["tenant_id"], "generation": generation["generation_id"]},
    ).scalar_one_or_none()
    if active_operation:
        raise AcceptanceError(
            409, "GENERATION_ACTIVATION_IN_PROGRESS", "Activation already owns the generation."
        )
    return fence


def select_attempt(
    connection: Connection,
    generation: RowMapping,
    kind: Kind,
    identifier: UUID | None,
    supersedes: UUID | None,
    catchup_id: UUID | None = None,
) -> tuple[RowMapping | None, RowMapping | None]:
    table = f"generation_{kind}_attempt"
    identity = "catchup_id" if kind == "catchup" else "validation_id"
    params = {
        "tenant": generation["tenant_id"],
        "generation": generation["generation_id"],
        "identity": identifier,
    }
    predicate = (
        f"{identity}=:identity" if identifier else "generation_id=:generation AND attempt_number=1"
    )
    existing = (
        connection.execute(
            text(f"SELECT * FROM platform.{table} WHERE tenant_id=:tenant AND {predicate}"), params
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        if existing["generation_id"] != generation["generation_id"] or (
            identifier is not None
            and (
                existing["supersedes_id"] != supersedes
                or (kind == "validation" and existing["catchup_id"] != catchup_id)
            )
        ):
            raise AcceptanceError(
                409, "IDEMPOTENCY_CONFLICT", "Attempt identity already has a different request."
            )
        return existing, None
    current = (
        connection.execute(
            text(
                f"SELECT * FROM platform.generation_{kind} WHERE tenant_id=:tenant AND generation_id=:generation FOR UPDATE"
            ),
            params,
        )
        .mappings()
        .one_or_none()
    )
    if (current is None and supersedes is not None) or (
        current is not None and current[identity] != supersedes
    ):
        raise AcceptanceError(
            409,
            "ATTEMPT_PREDECESSOR_CONFLICT",
            "A new attempt must supersede the exact current attempt.",
        )
    allowed = ("caught_up", "failed") if kind == "catchup" else ("validated", "stale", "failed")
    if current is not None and current["status"] not in allowed:
        raise AcceptanceError(
            409,
            "ATTEMPT_NOT_RECOVERABLE",
            "The previous attempt is unfinished or terminally invalidated.",
        )
    return None, current


def relinquish(connection: Connection, generation: RowMapping, kind: Kind) -> None:
    connection.execute(
        text(
            f"UPDATE platform.generation_{kind}_attempt SET is_current=false WHERE tenant_id=:tenant AND generation_id=:generation AND is_current"
        ),
        {"tenant": generation["tenant_id"], "generation": generation["generation_id"]},
    )


def read_attempt(
    connection: Connection, generation: RowMapping, kind: Kind, identifier: UUID
) -> RowMapping:
    identity = "catchup_id" if kind == "catchup" else "validation_id"
    row = (
        connection.execute(
            text(
                f"SELECT * FROM platform.generation_{kind}_attempt WHERE tenant_id=:tenant AND generation_id=:generation AND {identity}=:identity"
            ),
            {
                "tenant": generation["tenant_id"],
                "generation": generation["generation_id"],
                "identity": identifier,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation attempt not found.")
    return row


def actor_current(connection: Connection, tenant: str, source: str, principal: str) -> bool:
    # Workers prove lifecycle ownership through the existing fenced boundary
    # functions; direct ownership_scope reads intentionally remain source-scoped.
    return bool(
        connection.execute(
            text("""SELECT EXISTS (
      SELECT FROM platform.source_registration r
      WHERE r.tenant_id=:tenant AND r.source_id=:source AND r.principal_id=:principal
        AND r.active)"""),
            {"tenant": tenant, "source": source, "principal": principal},
        ).scalar_one()
    )
