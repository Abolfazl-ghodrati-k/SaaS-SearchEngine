"""Authenticated stateless lexical registry validation and preview API."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.contracts.lexical_registry import (
    LexicalRegistryCandidate,
    LexicalRegistryPreview,
)
from search_platform.tenancy.authentication import Claims, authenticated_transaction

from .lexical_registry import preview

router = APIRouter()


@router.post(
    "/v1/lexical-registries/preview",
    response_model=LexicalRegistryPreview,
    responses=errors,
)
def preview_registry(
    candidate: LexicalRegistryCandidate,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> LexicalRegistryPreview:
    with authenticated_transaction(request.app.state.engine, claims) as (_, context):
        tenant_id = context.tenant_id
    return preview(tenant_id, candidate)
