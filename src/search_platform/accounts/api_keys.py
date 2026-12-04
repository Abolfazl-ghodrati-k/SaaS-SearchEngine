"""Customer-owned integration keys. The full secret is returned only at creation."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from search_platform.accounts.api import call, require_account
from search_platform.accounts.api_key_security import generate_key
from search_platform.canonical_acceptance.api import authenticate
from search_platform.contracts.errors import AcceptanceError
from search_platform.tenancy.authentication import Claims, authenticated_transaction

router = APIRouter(tags=["Integration API keys"])
Authenticated = Annotated[Claims, Depends(authenticate)]
Scope = Literal["search:read", "catalog:read", "catalog:write", "events:read", "events:write"]
COLUMNS = "key_id,name,prefix,scopes,created_at,expires_at,revoked_at"


class KeyInfo(BaseModel):
    key_id: UUID
    name: str
    prefix: str
    scopes: list[Scope]
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


class CreatedKey(KeyInfo):
    secret: str


class CreateKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=80)]
    scopes: Annotated[list[Scope], Field(min_length=1, max_length=5)] = ["search:read"]
    expires_in_days: Annotated[int, Field(strict=True, ge=1, le=365)] = 90

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("Use a nonempty printable key name")
        return value


@router.get("/v1/api-keys", response_model=list[KeyInfo])
def list_keys(
    request: Request,
    response: Response,
    claims: Authenticated,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[dict[str, Any]]:
    response.headers["Cache-Control"] = "no-store"
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        return [
            dict(row)
            for row in connection.execute(
                text(
                    f"SELECT {COLUMNS} FROM platform.customer_api_key WHERE tenant_id=:tenant "
                    "ORDER BY created_at DESC,key_id DESC LIMIT :limit OFFSET :offset"
                ),
                {"tenant": claims.tenant_id, "limit": page_size, "offset": (page - 1) * page_size},
            ).mappings()
        ]


@router.post("/v1/api-keys", status_code=201, response_model=CreatedKey)
def create_key(
    body: CreateKey, request: Request, response: Response, claims: Authenticated
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    identifier, secret, digest = generate_key()
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        result = call(
            connection,
            "api_key_create(CAST(:id AS uuid),:name,:prefix,:digest,CAST(:scopes AS text[]),:days)",
            id=str(UUID(hex=identifier)),
            name=body.name,
            prefix=secret[:12],
            digest=digest,
            scopes=sorted(set(body.scopes)),
            days=body.expires_in_days,
        )
    if result is None:
        raise AcceptanceError(
            409,
            "API_KEY_LIMIT_REACHED",
            "Revoke an active key before creating another (maximum 20).",
        )
    return {**result, "secret": secret}


@router.post("/v1/api-keys/{key_id}/revoke", response_model=KeyInfo)
def revoke_key(
    key_id: UUID, request: Request, response: Response, claims: Authenticated
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        require_account(connection, claims)
        result = call(connection, "api_key_revoke(CAST(:id AS uuid))", id=str(key_id))
    if result is None:
        raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "API key not found.")
    return dict(result)
