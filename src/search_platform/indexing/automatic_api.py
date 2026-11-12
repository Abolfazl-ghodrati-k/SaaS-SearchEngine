"""Tenant-authenticated, bounded automatic indexing progress."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.tenancy.authentication import Claims, authenticated_transaction

router = APIRouter()


@router.get("/v1/catalog/search-status", responses=errors)
def search_status(
    request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        active = connection.execute(
            text("""SELECT generation_id FROM platform.search_generation
          WHERE tenant_id=:tenant AND state='active'"""),
            {"tenant": claims.tenant_id},
        ).scalar_one_or_none()
        setup = (
            connection.execute(
                text("""SELECT phase,registry_id,registry_revision,
          generation_id,last_error_code,updated_at FROM platform.automatic_index_setup
          WHERE tenant_id=:tenant"""),
                {"tenant": claims.tenant_id},
            )
            .mappings()
            .one_or_none()
        )
        has_items = connection.execute(
            text("""SELECT EXISTS(SELECT FROM platform.canonical_item
          WHERE tenant_id=:tenant)"""),
            {"tenant": claims.tenant_id},
        ).scalar_one()
    status = "ready" if active else ("empty" if not has_items else "indexing")
    if active is None and setup is not None and setup["phase"] == "needs_attention":
        status = "needs_attention"
    return {
        "tenant_id": claims.tenant_id,
        "status": status,
        "generation_id": None if active is None else str(active),
        "setup": None if setup is None else dict(setup),
        "indexed_serving_enabled": request.app.state.settings.search_indexed_enabled,
        "publication_required": True,
    }
