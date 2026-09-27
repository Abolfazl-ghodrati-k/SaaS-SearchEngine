"""Authenticated immutable serving evidence and compatibility APIs."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.configuration import serving_baseline, serving_compatibility
from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.serving_baseline import (
    ServingBaselineCreationResponse,
    ServingBaselineRequest,
    ServingBaselineResponse,
    ServingCompatibilityCreationResponse,
    ServingCompatibilityRequest,
    ServingCompatibilityResponse,
)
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
