"""Bounded source-owned collection browsing for the customer catalog editor."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import text

from search_platform.accounts.api import require_account
from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.catalog.service import read_body
from search_platform.tenancy.authentication import Claims, authenticated_transaction

router = APIRouter()
Kind = Literal["item", "brand", "model", "taxonomy", "category", "group", "offer", "inventory"]


@router.get("/v1/catalog-collections/{kind}", responses=errors)
def browse(
    kind: Kind,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
    after: str = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, context):
        require_account(connection, claims)
        params = {
            "tenant": context.tenant_id,
            "source": claims.source_id,
            "after": after,
            "limit": limit + 1,
        }
        if kind == "item":
            rows = (
                connection.execute(
                    text("""SELECT item_id AS id,incarnation,
              head_revision,domain_revision,lifecycle,metadata AS payload
              FROM platform.canonical_item WHERE tenant_id=:tenant AND source_id=:source
              AND item_id>:after AND lifecycle<>'tombstoned' ORDER BY item_id LIMIT :limit"""),
                    params,
                )
                .mappings()
                .all()
            )
            items = [dict(r) for r in rows[:limit]]
        else:
            rows = (
                connection.execute(
                    text("""SELECT entity_id AS id,incarnation,
              head_revision,domain_revision,lifecycle FROM platform.catalog_identity
              WHERE tenant_id=:tenant AND source_id=:source AND entity_type=:kind
              AND entity_id>:after AND lifecycle<>'tombstoned' ORDER BY entity_id LIMIT :limit"""),
                    {**params, "kind": kind},
                )
                .mappings()
                .all()
            )
            items = [
                {**r, "payload": read_body(connection, context.tenant_id, kind, r["id"])}
                for r in rows[:limit]
            ]
        return {"items": items, "next_after": items[-1]["id"] if len(rows) > limit else None}
