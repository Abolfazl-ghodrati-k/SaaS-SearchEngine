"""Authenticated source-scoped control of a non-serving generation rebuild."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.contracts.generation_rebuild import GenerationRebuildStatus
from search_platform.contracts.generation_rebuild_diagnostics import GenerationRebuildDiagnostics
from search_platform.indexing.observability import read_diagnostics
from search_platform.indexing.rebuild import read
from search_platform.indexing.rebuild import request as request_rebuild_job
from search_platform.tenancy.authentication import Claims

router = APIRouter()


@router.post(
    "/v1/generations/{generation_id}/rebuild",
    response_model=GenerationRebuildStatus,
    status_code=202,
    responses={**errors, 200: {"model": GenerationRebuildStatus}},
)
def request_rebuild(
    generation_id: UUID,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationRebuildStatus:
    result = request_rebuild_job(request.app.state.engine, claims, generation_id)
    response.status_code = 200 if result.duplicate else 202
    return result


@router.get(
    "/v1/generations/{generation_id}/rebuild",
    response_model=GenerationRebuildStatus,
    responses=errors,
)
def get_rebuild(
    generation_id: UUID, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> GenerationRebuildStatus:
    return read(request.app.state.engine, claims, generation_id)


@router.get(
    "/v1/generations/{generation_id}/rebuild/diagnostics",
    response_model=GenerationRebuildDiagnostics,
    responses=errors,
)
def get_rebuild_diagnostics(
    generation_id: UUID, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> GenerationRebuildDiagnostics:
    return read_diagnostics(request.app.state.engine, claims, generation_id)
