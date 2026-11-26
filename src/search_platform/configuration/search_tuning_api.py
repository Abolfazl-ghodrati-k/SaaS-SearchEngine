"""Customer configuration controls; preview uses serving admission, not public billing."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.configuration import search_tuning
from search_platform.contracts.search_tuning import AliasPreparation, AliasPreview, AliasPublication
from search_platform.search.tuning_preview import compare
from search_platform.tenancy.authentication import Claims

router = APIRouter(prefix="/v1/search-tuning/aliases")


@router.get("", responses=errors)
def read(request: Request, claims: Annotated[Claims, Depends(authenticate)]) -> dict[str, Any]:
    return search_tuning.status(
        request.app.state.engine, claims, request.app.state.settings.search_indexed_enabled
    )


@router.post("/revisions", responses=errors)
def publish(
    body: AliasPublication, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, Any]:
    return search_tuning.save(request.app.state.engine, claims, body, request.state.request_id)


@router.post("/prepare", responses=errors)
def prepare(
    body: AliasPreparation, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, Any]:
    return search_tuning.save(request.app.state.engine, claims, body, request.state.request_id)


@router.post("/preview", responses=errors)
def preview(
    body: AliasPreview, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, Any]:
    return compare(
        request.app.state.engine,
        request.app.state.search_engine,
        request.app.state.settings,
        claims,
        body,
    )
