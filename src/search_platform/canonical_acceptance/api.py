import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from search_platform.canonical_acceptance.service import accept_item, read_receipt
from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import (
    AcceptanceResponse,
    ErrorResponse,
    ItemMutation,
    ReceiptResponse,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.tenancy.authentication import Claims, verify_bearer

router = APIRouter()
logger = logging.getLogger("search_platform.audit")
bearer = HTTPBearer(auto_error=False)


def authenticate(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> Claims:
    authorization = (
        None if credentials is None else f"{credentials.scheme} {credentials.credentials}"
    )
    claims = verify_bearer(authorization, Settings())
    request.state.claims = claims
    return claims


errors: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse} for status in (400, 401, 403, 404, 409, 413, 500, 503)
}

errors["4XX"] = {"model": ErrorResponse}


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
