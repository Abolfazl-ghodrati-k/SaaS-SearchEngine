"""Durable scope exclusion for bounded snapshot application."""

from sqlalchemy import Connection, text

from search_platform.contracts.errors import AcceptanceError


def reject_active_apply(
    connection: Connection, tenant_id: str, source_id: str, scope_id: str
) -> None:
    active = connection.execute(
        text("""SELECT 1 FROM platform.snapshot_apply
        WHERE tenant_id=:tenant AND source_id=:source AND scope_id=:scope
          AND status IN ('pending','applying','retry_wait') LIMIT 1"""),
        {"tenant": tenant_id, "source": source_id, "scope": scope_id},
    ).scalar_one_or_none()
    if active is not None:
        raise AcceptanceError(
            409,
            "SNAPSHOT_FENCE_CONFLICT",
            "Snapshot apply owns the scope; refresh the scope checkpoint after it completes.",
        )
