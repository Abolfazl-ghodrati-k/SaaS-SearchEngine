import logging
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from opentelemetry import trace

from search_platform.canonical_acceptance.recovery import read_entity, read_owned_scope, read_scope
from search_platform.canonical_acceptance.service import accept_item, read_receipt
from search_platform.contracts.acceptance import (
    AcceptanceResponse,
    ErrorResponse,
    ItemMutation,
    OpaqueId,
    ReceiptResponse,
)
from search_platform.contracts.canonical_recovery import (
    CanonicalEntityState,
    CanonicalScopeCheckpoint,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.performance import dispatched
from search_platform.tenancy.authentication import Claims
from search_platform.tenancy.request_authentication import authenticate_request

router = APIRouter()
logger = logging.getLogger("search_platform.audit")
bearer = HTTPBearer(auto_error=False)


def authenticate(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> Claims:
    return authenticate_request(request)


async def observed_authenticate(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Claims:
    return await dispatched("authentication", authenticate, request, credentials)


errors: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse} for status in (400, 401, 403, 404, 409, 413, 500, 503)
}

errors["4XX"] = {"model": ErrorResponse}


@router.get(
    "/v1/canonical/entities/{type}/{id}",
    response_model=CanonicalEntityState,
    responses=errors,
)
def canonical_entity(
    type: Literal["item"],
    id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> CanonicalEntityState:
    result = read_entity(request.app.state.engine, claims, type, id)
    logger.info(
        "canonical_entity_read tenant=%s source=%s type=%s request_id=%s",
        claims.tenant_id,
        claims.source_id,
        type,
        request.state.request_id,
    )
    return result


@router.get(
    "/v1/canonical/scopes/{scope_id}/checkpoint",
    response_model=CanonicalScopeCheckpoint,
    responses=errors,
)
def canonical_scope_checkpoint(
    scope_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> CanonicalScopeCheckpoint:
    result = read_scope(request.app.state.engine, claims, scope_id)
    logger.info(
        "canonical_scope_read tenant=%s source=%s scope=%s request_id=%s",
        claims.tenant_id,
        claims.source_id,
        scope_id,
        request.state.request_id,
    )
    return result


@router.post(
    "/v1/canonical/mutations",
    response_model=AcceptanceResponse,
    status_code=202,
    responses={**errors, 200: {"model": AcceptanceResponse}},
)
def create(
    mutation: ItemMutation,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> AcceptanceResponse:
    key = request.headers.get("idempotency-key")
    if key is not None and key != mutation.event_id:
        raise AcceptanceError(
            400, "INVALID_REQUEST", "Idempotency-Key must equal event_id when supplied."
        )
    result = accept_item(request.app.state.engine, claims, mutation, request.state.request_id)
    trace.get_current_span().set_attribute("workflow.receipt_id", str(result.receipt_id))
    response.status_code = 200 if result.duplicate else 202
    logger.info(
        "canonical_acceptance tenant=%s source=%s receipt=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        claims.source_id,
        result.receipt_id,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get("/v1/receipts/{receipt_id}", response_model=ReceiptResponse, responses=errors)
def receipt(
    receipt_id: UUID, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> ReceiptResponse:
    result = read_receipt(request.app.state.engine, claims, str(receipt_id))
    logger.info(
        "receipt_read tenant=%s source=%s receipt=%s request_id=%s",
        claims.tenant_id,
        claims.source_id,
        str(receipt_id),
        request.state.request_id,
    )
    return result


@router.get(
    "/v1/canonical/owned-item-scope", response_model=CanonicalScopeCheckpoint, responses=errors
)
def owned_item_scope(
    request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> CanonicalScopeCheckpoint:
    return read_owned_scope(request.app.state.engine, claims)
