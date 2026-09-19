"""Authenticated publication API."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.publication import PublicationRequest, PublicationResponse
from search_platform.publication.service import publish
from search_platform.tenancy.authentication import Claims

router = APIRouter()
logger = logging.getLogger("search_platform.audit")


@router.post(
    "/v1/publications",
    response_model=PublicationResponse,
    status_code=202,
    responses={**errors, 200: {"model": PublicationResponse}},
)
def create_publication(
    publication: PublicationRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PublicationResponse:
    key = request.headers.get("idempotency-key")
    if key is not None and key != publication.publication_id:
        raise AcceptanceError(
            400, "INVALID_REQUEST", "Idempotency-Key must equal publication_id when supplied."
        )
    result = publish(request.app.state.engine, claims, publication, request.state.request_id)
    response.status_code = 200 if result.duplicate else 202
    logger.info(
        "canonical_publication tenant=%s source=%s publication=%s items=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        claims.source_id,
        result.publication_id,
        len(result.items),
        result.duplicate,
        request.state.request_id,
    )
    return result
