"""Authenticated typed catalog acceptance and canonical recovery."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.catalog import service
from search_platform.contracts.catalog import CatalogMutation, Kind, OpaqueId
from search_platform.tenancy.authentication import Claims

router = APIRouter()


@router.post("/v1/catalog/mutations", status_code=202, responses=errors)
def mutate(
    request: Request, mutation: CatalogMutation, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, Any]:
    return service.accept(request.app.state.engine, claims, mutation)


@router.get("/v1/catalog/{kind}/{entity_id}", responses=errors)
def canonical(
    request: Request,
    kind: Kind,
    entity_id: OpaqueId,
    claims: Annotated[Claims, Depends(authenticate)],
) -> dict[str, Any]:
    return service.read(request.app.state.engine, claims, kind, entity_id)
