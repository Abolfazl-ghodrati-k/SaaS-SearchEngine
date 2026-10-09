"""Authenticated source-scoped control of a non-serving generation rebuild."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.configuration.serving_baseline_api import key_matches
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_abandonment import (
    GenerationAbandonmentRequest,
    GenerationAbandonmentStatus,
)
from search_platform.contracts.generation_activation import GenerationActivationResult
from search_platform.contracts.generation_catchup import GenerationCatchupStatus
from search_platform.contracts.generation_cleanup import (
    GenerationCleanupRequest,
    GenerationCleanupStatus,
)
from search_platform.contracts.generation_rebuild import GenerationRebuildStatus
from search_platform.contracts.generation_rebuild_diagnostics import GenerationRebuildDiagnostics
from search_platform.contracts.generation_retirement import (
    GenerationRetirementRequest,
    GenerationRetirementStatus,
)
from search_platform.contracts.generation_rollback import (
    GenerationRollbackRequest,
    GenerationRollbackStatus,
)
from search_platform.contracts.generation_validation import GenerationValidationStatus
from search_platform.indexing import abandonment
from search_platform.indexing.activation import activate
from search_platform.indexing.catchup import read as read_catchup
from search_platform.indexing.catchup import request as request_catchup_job
from search_platform.indexing.cleanup import read as read_cleanup
from search_platform.indexing.cleanup import request as request_cleanup_job
from search_platform.indexing.observability import read_diagnostics
from search_platform.indexing.rebuild import read
from search_platform.indexing.rebuild import request as request_rebuild_job
from search_platform.indexing.retirement import read as read_retirement
from search_platform.indexing.retirement import request as retire_generation
from search_platform.indexing.rollback import read as read_rollback
from search_platform.indexing.rollback import request as request_rollback_job
from search_platform.indexing.validation import read as read_validation
from search_platform.indexing.validation import request as request_validation_job
from search_platform.tenancy.authentication import Claims

router = APIRouter()


@router.post(
    "/v1/generations/{generation_id}/cleanup",
    response_model=GenerationCleanupStatus,
    status_code=202,
    responses={**errors, 200: {"model": GenerationCleanupStatus}},
    description="Persist exact retired-generation physical cleanup authority for leased execution.",
)
def request_generation_cleanup(
    generation_id: UUID,
    body: GenerationCleanupRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
    cleanup_id: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> GenerationCleanupStatus:
    result = request_cleanup_job(
        request.app.state.engine, claims, generation_id, cleanup_id, request.state.request_id
    )
    response.status_code = 200 if result.duplicate else 202
    return result


@router.get(
    "/v1/generations/{generation_id}/cleanup",
    response_model=GenerationCleanupStatus,
    responses=errors,
)
def get_generation_cleanup(
    generation_id: UUID,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationCleanupStatus:
    return read_cleanup(request.app.state.engine, claims, generation_id)


@router.post(
    "/v1/generations/{generation_id}/retirement",
    response_model=GenerationRetirementStatus,
    status_code=201,
    responses={**errors, 200: {"model": GenerationRetirementStatus}},
    description="Atomically retire one retained generation; its physical index and history remain.",
)
def request_generation_retirement(
    generation_id: UUID,
    body: GenerationRetirementRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
    retirement_id: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> GenerationRetirementStatus:
    result = retire_generation(
        request.app.state.engine, claims, generation_id, retirement_id, request.state.request_id
    )
    response.status_code = 200 if result.duplicate else 201
    return result


@router.get(
    "/v1/generations/{generation_id}/retirement",
    response_model=GenerationRetirementStatus,
    responses=errors,
)
def get_generation_retirement(
    generation_id: UUID,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationRetirementStatus:
    return read_retirement(request.app.state.engine, claims, generation_id)


@router.post(
    "/v1/generation-rollbacks",
    response_model=GenerationRollbackStatus,
    status_code=202,
    responses={**errors, 200: {"model": GenerationRollbackStatus}},
    description="Persist an exact retained-generation rollback intent. The worker first converges the immutable physical index through the captured canonical boundary; no alias is used.",
)
def request_generation_rollback(
    body: GenerationRollbackRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationRollbackStatus:
    key = request.headers.get("idempotency-key")
    if key is not None and key != str(body.rollback_id):
        raise AcceptanceError(
            400, "INVALID_REQUEST", "Idempotency-Key must equal rollback_id when supplied."
        )
    result = request_rollback_job(
        request.app.state.engine,
        claims,
        body.rollback_id,
        body.target_generation_id,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 202
    return result


@router.get(
    "/v1/generation-rollbacks/{rollback_id}",
    response_model=GenerationRollbackStatus,
    responses=errors,
    description="Read exact durable rollback applicability, progress, failure, and serving evidence.",
)
def get_generation_rollback(
    rollback_id: UUID,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationRollbackStatus:
    return read_rollback(request.app.state.engine, claims, rollback_id)


@router.post(
    "/v1/generations/{generation_id}/activate",
    response_model=GenerationActivationResult,
    responses=errors,
)
def activate_generation(
    generation_id: UUID,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
    activation_request_id: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> GenerationActivationResult:
    return activate(request.app.state.engine, claims, generation_id, activation_request_id)


@router.post(
    "/v1/generations/{generation_id}/validate",
    response_model=GenerationValidationStatus,
    status_code=202,
    responses={**errors, 200: {"model": GenerationValidationStatus}},
)
def request_validation(
    generation_id: UUID,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationValidationStatus:
    result = request_validation_job(request.app.state.engine, claims, generation_id)
    response.status_code = 200 if result.duplicate else 202
    return result


@router.get(
    "/v1/generations/{generation_id}/validation",
    response_model=GenerationValidationStatus,
    responses=errors,
)
def get_validation(
    generation_id: UUID, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> GenerationValidationStatus:
    return read_validation(request.app.state.engine, claims, generation_id)


@router.post(
    "/v1/generations/{generation_id}/catch-up",
    response_model=GenerationCatchupStatus,
    status_code=202,
    responses={**errors, 200: {"model": GenerationCatchupStatus}},
)
def request_catchup(
    generation_id: UUID,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationCatchupStatus:
    result = request_catchup_job(request.app.state.engine, claims, generation_id)
    response.status_code = 200 if result.duplicate else 202
    return result


@router.get(
    "/v1/generations/{generation_id}/catch-up",
    response_model=GenerationCatchupStatus,
    responses=errors,
)
def get_catchup(
    generation_id: UUID, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> GenerationCatchupStatus:
    return read_catchup(request.app.state.engine, claims, generation_id)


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


@router.post(
    "/v1/generations/{generation_id}/abandonment",
    response_model=GenerationAbandonmentStatus,
    status_code=201,
    responses=errors,
)
def abandon_generation(
    generation_id: UUID,
    body: GenerationAbandonmentRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationAbandonmentStatus:
    key_matches(request, str(body.abandonment_id))
    result = abandonment.request(
        request.app.state.engine, claims, generation_id, body, request.state.request_id
    )
    response.status_code = 200 if result.duplicate else 201
    return result


@router.get(
    "/v1/generations/{generation_id}/abandonment",
    response_model=GenerationAbandonmentStatus,
    responses=errors,
)
def get_abandonment(
    generation_id: UUID, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> GenerationAbandonmentStatus:
    return abandonment.read(request.app.state.engine, claims, generation_id)
