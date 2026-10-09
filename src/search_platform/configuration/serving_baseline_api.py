"""Authenticated immutable serving evidence and compatibility APIs."""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.configuration import (
    compiled_index_construction,
    generation_construction,
    generation_planning,
    serving_baseline,
    serving_compatibility,
)
from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.compiled_index_construction import (
    CompiledIndexConstructionRequest,
    CompiledIndexConstructionStatus,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_activation import (
    PlanGenerationActivationAttemptRequest,
    PlanGenerationActivationRequest,
    PlanGenerationActivationStatus,
)
from search_platform.contracts.generation_catchup import (
    PlanGenerationCatchupAttemptRequest,
    PlanGenerationCatchupRequest,
    PlanGenerationCatchupStatus,
)
from search_platform.contracts.generation_planning import (
    GenerationConstructionCreationResponse,
    GenerationConstructionRequest,
    GenerationConstructionResponse,
    GenerationPlanCreationResponse,
    GenerationPlanRequest,
    GenerationPlanResponse,
)
from search_platform.contracts.generation_rebuild import (
    PlanGenerationRebuildRequest,
    PlanGenerationRebuildStatus,
)
from search_platform.contracts.generation_validation import (
    PlanGenerationValidationAttemptRequest,
    PlanGenerationValidationRequest,
    PlanGenerationValidationStatus,
)
from search_platform.contracts.serving_baseline import (
    ServingBaselineCreationResponse,
    ServingBaselineRequest,
    ServingBaselineResponse,
    ServingCompatibilityCreationResponse,
    ServingCompatibilityRequest,
    ServingCompatibilityResponse,
)
from search_platform.indexing import catchup as generation_catchup
from search_platform.indexing import plan_activation as generation_activation
from search_platform.indexing import rebuild as generation_rebuild
from search_platform.indexing import validation as generation_validation
from search_platform.tenancy.authentication import Claims

router = APIRouter()
logger = logging.getLogger("search_platform.audit")


def key_matches(request: Request, identity: str) -> None:
    key = request.headers.get("idempotency-key")
    if key is not None and key != identity:
        raise AcceptanceError(
            400, "INVALID_REQUEST", "Idempotency-Key must match the body identity."
        )


@router.post(
    "/v1/serving-baselines",
    response_model=ServingBaselineCreationResponse,
    status_code=201,
    responses={**errors, 200: {"model": ServingBaselineCreationResponse}},
    description="Capture the explicitly fenced active generation's fixed runtime. Exact retry returns 200, including historical evidence; conflicting identity or stale fence returns 409. No generation is changed.",
)
def capture_baseline(
    body: ServingBaselineRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> ServingBaselineCreationResponse:
    key_matches(request, body.baseline_id)
    result = serving_baseline.create(
        request.app.state.engine, claims, body, request.state.request_id
    )
    response.status_code = 200 if result.duplicate else 201
    logger.info(
        "serving_baseline_captured tenant=%s baseline=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        result.baseline_id,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    "/v1/serving-baselines/{baseline_id}",
    response_model=ServingBaselineResponse,
    responses=errors,
    description="Recover exact immutable historical evidence without substituting today's serving generation.",
)
def get_baseline(
    baseline_id: OpaqueId, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> ServingBaselineResponse:
    return serving_baseline.read(request.app.state.engine, claims, baseline_id)


BASE = "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/serving-compatibility-analyses"


@router.post(
    BASE,
    response_model=ServingCompatibilityCreationResponse,
    status_code=201,
    responses={**errors, 200: {"model": ServingCompatibilityCreationResponse}},
    description="Compare exact serving evidence (or explicit bootstrap) to an existing compiled activation target. Legacy transitions require reconstruction. Exact retry returns original evidence and current eligibility; changed identities conflict. Registry-only analyses remain separate.",
)
def analyze_serving(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    body: ServingCompatibilityRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> ServingCompatibilityCreationResponse:
    key_matches(request, body.analysis_id)
    result = serving_compatibility.create(
        request.app.state.engine, claims, registry_id, activation_id, body, request.state.request_id
    )
    response.status_code = 200 if result.duplicate else 201
    logger.info(
        "serving_compatibility_created tenant=%s analysis=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        result.analysis_id,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    BASE + "/{analysis_id}",
    response_model=ServingCompatibilityResponse,
    responses=errors,
    description="Recover immutable compatibility evidence and evaluate its current serving fence. Eligibility is an observation, not authorization to execute without rechecking.",
)
def get_analysis(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    analysis_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> ServingCompatibilityResponse:
    return serving_compatibility.read(
        request.app.state.engine, claims, registry_id, activation_id, analysis_id
    )


PLANS = "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/generation-plans"


@router.post(
    PLANS,
    response_model=GenerationPlanCreationResponse,
    status_code=201,
    responses={**errors, 200: {"model": GenerationPlanCreationResponse}},
    description="Persist an immutable execution-free plan from one currently eligible serving-aware compatibility analysis. Exact retry returns the original plan; stale serving evidence or conflicting identity returns 409.",
)
def create_generation_plan(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    body: GenerationPlanRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationPlanCreationResponse:
    key_matches(request, body.plan_id)
    result = generation_planning.create(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        body,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 201
    logger.info(
        "generation_plan_created tenant=%s plan=%s analysis=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        result.plan_id,
        result.compatibility_analysis_id,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    PLANS + "/{plan_id}",
    response_model=GenerationPlanResponse,
    responses=errors,
    description="Recover one exact immutable generation plan without constructing or changing a generation.",
)
def get_generation_plan(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationPlanResponse:
    return generation_planning.read(
        request.app.state.engine, claims, registry_id, activation_id, plan_id
    )


CONSTRUCTION = PLANS + "/{plan_id}/generation"


@router.post(
    CONSTRUCTION,
    response_model=GenerationConstructionCreationResponse,
    status_code=201,
    responses={**errors, 200: {"model": GenerationConstructionCreationResponse}},
    description="Construct exactly one durable pre-execution generation identity from the immutable plan. The empty request cannot restate provenance. Exact retry returns the same generation. No OpenSearch or execution work is created.",
)
def construct_generation(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    body: GenerationConstructionRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationConstructionCreationResponse:
    key_matches(request, plan_id)
    result = generation_construction.create(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 201
    logger.info(
        "generation_constructed tenant=%s plan=%s generation=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        plan_id,
        result.generation_id,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    CONSTRUCTION,
    response_model=GenerationConstructionResponse,
    responses=errors,
    description="Recover the exact plan-bound generation identity and verify immutable plan and compilation provenance.",
)
def get_constructed_generation(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> GenerationConstructionResponse:
    return generation_construction.read(
        request.app.state.engine, claims, registry_id, activation_id, plan_id
    )


COMPILED_INDEX = CONSTRUCTION + "/compiled-index"


@router.post(
    COMPILED_INDEX,
    response_model=CompiledIndexConstructionStatus,
    status_code=202,
    responses={**errors, 200: {"model": CompiledIndexConstructionStatus}},
    description="Request leased construction of the plan-bound generation's exact compiled OpenSearch index. The empty body cannot restate physical identity or provenance. Exact retry recovers the same durable job.",
)
def request_compiled_index(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    body: CompiledIndexConstructionRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> CompiledIndexConstructionStatus:
    key_matches(request, plan_id)
    result = compiled_index_construction.request(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 202
    logger.info(
        "compiled_index_construction_requested tenant=%s plan=%s generation=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        plan_id,
        result.generation_id,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    COMPILED_INDEX,
    response_model=CompiledIndexConstructionStatus,
    responses=errors,
    description="Recover durable construction, verification, and retry evidence for the exact plan-bound physical index.",
)
def get_compiled_index(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> CompiledIndexConstructionStatus:
    return compiled_index_construction.read(
        request.app.state.engine, claims, registry_id, activation_id, plan_id
    )


REBUILD = CONSTRUCTION + "/rebuild"


@router.post(
    REBUILD,
    response_model=PlanGenerationRebuildStatus,
    status_code=202,
    responses={**errors, 200: {"model": PlanGenerationRebuildStatus}},
    description="Capture one immutable canonical high-water boundary and request bounded population of the exact verified plan-bound physical index. No catch-up, validation, activation, alias, or serving change occurs.",
)
def request_generation_rebuild(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    body: PlanGenerationRebuildRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationRebuildStatus:
    key_matches(request, plan_id)
    result = generation_rebuild.request_plan(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 202
    logger.info(
        "generation_rebuild_requested tenant=%s plan=%s generation=%s baseline=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        plan_id,
        result.generation_id,
        result.baseline_digest,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    REBUILD,
    response_model=PlanGenerationRebuildStatus,
    responses=errors,
    description="Recover the immutable baseline, exact physical-index provenance, progress, retries, and completion evidence for one plan-bound rebuild.",
)
def get_generation_rebuild(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationRebuildStatus:
    return generation_rebuild.read_plan(
        request.app.state.engine, claims, registry_id, activation_id, plan_id
    )


CATCHUP = CONSTRUCTION + "/catch-up"


@router.post(
    CATCHUP,
    response_model=PlanGenerationCatchupStatus,
    status_code=202,
    responses={**errors, 200: {"model": PlanGenerationCatchupStatus}},
    description="Capture one immutable post-rebuild target and request bounded convergence of the exact plan-bound physical index. No validation, activation, alias, or serving change occurs.",
)
def request_generation_catchup(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    body: PlanGenerationCatchupRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationCatchupStatus:
    key_matches(request, plan_id)
    result = generation_catchup.request_plan(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 202
    logger.info(
        "generation_catchup_requested tenant=%s plan=%s generation=%s target=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        plan_id,
        result.generation_id,
        result.target_digest,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    CATCHUP,
    response_model=PlanGenerationCatchupStatus,
    responses=errors,
    description="Recover immutable rebuild baseline B, catch-up target C, exact index provenance, progress, retries, and convergence evidence.",
)
def get_generation_catchup(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationCatchupStatus:
    return generation_catchup.read_plan(
        request.app.state.engine, claims, registry_id, activation_id, plan_id
    )


VALIDATION = CONSTRUCTION + "/validation"


@router.post(
    VALIDATION,
    response_model=PlanGenerationValidationStatus,
    status_code=202,
    responses={**errors, 200: {"model": PlanGenerationValidationStatus}},
    description="Capture immutable validation observation D and request serving-readiness checks for the exact converged plan-bound generation. No activation or serving change occurs.",
)
def request_generation_validation(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    body: PlanGenerationValidationRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationValidationStatus:
    key_matches(request, plan_id)
    result = generation_validation.request_plan(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 202
    logger.info(
        "generation_validation_requested tenant=%s plan=%s generation=%s validation=%s observation=%s classification=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        plan_id,
        result.generation_id,
        result.validation_id,
        result.observation_digest,
        result.observation_classification,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    VALIDATION,
    response_model=PlanGenerationValidationStatus,
    responses=errors,
    description="Recover immutable B/C/D provenance, readiness classification, bounded evidence, retries, and completion state for one plan-bound generation.",
)
def get_generation_validation(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationValidationStatus:
    return generation_validation.read_plan(
        request.app.state.engine, claims, registry_id, activation_id, plan_id
    )


ACTIVATION = CONSTRUCTION + "/activation"


@router.post(
    ACTIVATION,
    response_model=PlanGenerationActivationStatus,
    status_code=202,
    responses={**errors, 200: {"model": PlanGenerationActivationStatus}},
    description="Re-prove passed validation observation D and the plan serving fence, then request durable publication of the exact plan-bound generation.",
)
def request_generation_activation(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    body: PlanGenerationActivationRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationActivationStatus:
    key_matches(request, plan_id)
    result = generation_activation.request(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 202
    logger.info(
        "generation_activation_requested tenant=%s plan=%s generation=%s activation=%s status=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        plan_id,
        result.generation_id,
        result.generation_activation_id,
        result.status,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    ACTIVATION,
    response_model=PlanGenerationActivationStatus,
    responses=errors,
    description="Recover the immutable validation authorization, serving fence, retries, and final canonical serving evidence for one plan-bound activation.",
)
def get_generation_activation(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationActivationStatus:
    return generation_activation.read(
        request.app.state.engine, claims, registry_id, activation_id, plan_id
    )


@router.post(
    CONSTRUCTION + "/catch-up-attempts",
    response_model=PlanGenerationCatchupStatus,
    status_code=202,
    responses=errors,
)
def create_catchup_attempt(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    body: PlanGenerationCatchupAttemptRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationCatchupStatus:
    key_matches(request, str(body.catchup_id))
    result = generation_catchup.request_plan(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        request.state.request_id,
        catchup_id=body.catchup_id,
        supersedes_id=body.supersedes_id,
    )
    response.status_code = 200 if result.duplicate else 202
    return result


@router.get(
    CONSTRUCTION + "/catch-up-attempts/{catchup_id}",
    response_model=PlanGenerationCatchupStatus,
    responses=errors,
)
def get_catchup_attempt(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    catchup_id: UUID,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationCatchupStatus:
    return generation_catchup.read_plan(
        request.app.state.engine, claims, registry_id, activation_id, plan_id, catchup_id=catchup_id
    )


@router.post(
    CONSTRUCTION + "/validation-attempts",
    response_model=PlanGenerationValidationStatus,
    status_code=202,
    responses=errors,
)
def create_validation_attempt(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    body: PlanGenerationValidationAttemptRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationValidationStatus:
    key_matches(request, str(body.validation_id))
    result = generation_validation.request_plan(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        request.state.request_id,
        validation_id=body.validation_id,
        supersedes_id=body.supersedes_id,
        catchup_id=body.catchup_id,
    )
    response.status_code = 200 if result.duplicate else 202
    return result


@router.get(
    CONSTRUCTION + "/validation-attempts/{validation_id}",
    response_model=PlanGenerationValidationStatus,
    responses=errors,
)
def get_validation_attempt(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    validation_id: UUID,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationValidationStatus:
    return generation_validation.read_plan(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        validation_id=validation_id,
    )


@router.post(
    CONSTRUCTION + "/activation-attempts",
    response_model=PlanGenerationActivationStatus,
    status_code=202,
    responses=errors,
)
def create_activation_attempt(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    body: PlanGenerationActivationAttemptRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationActivationStatus:
    key_matches(request, str(body.generation_activation_id))
    result = generation_activation.request(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        request.state.request_id,
        generation_activation_id=body.generation_activation_id,
        supersedes_id=body.supersedes_id,
        validation_id=body.validation_id,
    )
    response.status_code = 200 if result.duplicate else 202
    return result


@router.get(
    CONSTRUCTION + "/activation-attempts/{generation_activation_id}",
    response_model=PlanGenerationActivationStatus,
    responses=errors,
)
def get_activation_attempt(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    plan_id: OpaqueId,
    generation_activation_id: UUID,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> PlanGenerationActivationStatus:
    return generation_activation.read(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        plan_id,
        generation_activation_id=generation_activation_id,
    )
