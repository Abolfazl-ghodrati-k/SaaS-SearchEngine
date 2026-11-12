"""Authenticated lexical registry validation, publication, and recovery API."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.contextual_facets import PolicyPublication, PolicyResponse
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import (
    LexicalRegistryActivationCreationResponse,
    LexicalRegistryActivationIntentResponse,
    LexicalRegistryActivationRequest,
    LexicalRegistryCandidate,
    LexicalRegistryCompatibilityCreationResponse,
    LexicalRegistryCompatibilityRequest,
    LexicalRegistryCompatibilityResponse,
    LexicalRegistryCompilationCreationResponse,
    LexicalRegistryCompilationRequest,
    LexicalRegistryCompilationResponse,
    LexicalRegistryHeadResponse,
    LexicalRegistryPreview,
    LexicalRegistryPublicationRequest,
    LexicalRegistryPublicationResponse,
    LexicalRegistryRevisionResponse,
)
from search_platform.tenancy.authentication import Claims, authenticated_transaction

from .lexical_registry import preview
from .lexical_registry_activation_store import create as create_activation_intent
from .lexical_registry_activation_store import read as read_activation_intent
from .lexical_registry_compatibility_store import create as create_compatibility_analysis
from .lexical_registry_compatibility_store import read as read_compatibility_analysis
from .lexical_registry_compilation_store import create as create_registry_compilation
from .lexical_registry_compilation_store import read as read_registry_compilation
from .lexical_registry_store import publish, read_head, read_revision

router = APIRouter()
logger = logging.getLogger("search_platform.audit")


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


@router.post(
    "/v1/lexical-registries/{registry_id}/revisions",
    response_model=LexicalRegistryPublicationResponse,
    status_code=201,
    responses={**errors, 200: {"model": LexicalRegistryPublicationResponse}},
)
def publish_registry(
    registry_id: OpaqueId,
    publication: LexicalRegistryPublicationRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> LexicalRegistryPublicationResponse:
    key = request.headers.get("idempotency-key")
    if key is not None and key != publication.publication_id:
        raise AcceptanceError(
            400,
            "INVALID_REQUEST",
            "Idempotency-Key must equal publication_id when supplied.",
        )
    result = publish(
        request.app.state.engine,
        claims,
        registry_id,
        publication,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 201
    logger.info(
        "lexical_registry_published tenant=%s registry=%s revision=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        registry_id,
        result.revision,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    "/v1/lexical-registries/{registry_id}/revisions/{revision}",
    response_model=LexicalRegistryRevisionResponse,
    responses=errors,
)
def get_registry_revision(
    registry_id: OpaqueId,
    revision: Annotated[int, Path(ge=1, le=9223372036854775807)],
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> LexicalRegistryRevisionResponse:
    return read_revision(request.app.state.engine, claims, registry_id, revision)


@router.post(
    "/v1/lexical-registries/{registry_id}/revisions/{revision}/compilations",
    response_model=LexicalRegistryCompilationCreationResponse,
    status_code=201,
    responses={**errors, 200: {"model": LexicalRegistryCompilationCreationResponse}},
)
def compile_registry_revision(
    registry_id: OpaqueId,
    revision: Annotated[int, Path(ge=1, le=9223372036854775807)],
    compilation: LexicalRegistryCompilationRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> LexicalRegistryCompilationCreationResponse:
    key = request.headers.get("idempotency-key")
    if key is not None and key != compilation.compilation_id:
        raise AcceptanceError(
            400,
            "INVALID_REQUEST",
            "Idempotency-Key must equal compilation_id when supplied.",
        )
    result = create_registry_compilation(
        request.app.state.engine,
        claims,
        registry_id,
        revision,
        compilation,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 201
    logger.info(
        "lexical_registry_compiled tenant=%s registry=%s revision=%s compilation=%s compiler=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        registry_id,
        revision,
        result.compilation_id,
        result.compiler_version,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    "/v1/lexical-registries/{registry_id}/revisions/{revision}/compilations/{compilation_id}",
    response_model=LexicalRegistryCompilationResponse,
    responses=errors,
)
def get_registry_compilation(
    registry_id: OpaqueId,
    revision: Annotated[int, Path(ge=1, le=9223372036854775807)],
    compilation_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> LexicalRegistryCompilationResponse:
    return read_registry_compilation(
        request.app.state.engine,
        claims,
        registry_id,
        revision,
        compilation_id,
    )


@router.get(
    "/v1/lexical-registries/{registry_id}/head",
    response_model=LexicalRegistryHeadResponse,
    responses=errors,
)
def get_registry_head(
    registry_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> LexicalRegistryHeadResponse:
    return read_head(request.app.state.engine, claims, registry_id)


@router.post(
    "/v1/lexical-registries/{registry_id}/activation-intents",
    response_model=LexicalRegistryActivationCreationResponse,
    status_code=201,
    responses={**errors, 200: {"model": LexicalRegistryActivationCreationResponse}},
)
def request_registry_activation(
    registry_id: OpaqueId,
    activation: LexicalRegistryActivationRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> LexicalRegistryActivationCreationResponse:
    key = request.headers.get("idempotency-key")
    if key is not None and key != activation.activation_id:
        raise AcceptanceError(
            400,
            "INVALID_REQUEST",
            "Idempotency-Key must equal activation_id when supplied.",
        )
    result = create_activation_intent(
        request.app.state.engine,
        claims,
        registry_id,
        activation,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 201
    logger.info(
        "lexical_registry_activation_requested tenant=%s registry=%s revision=%s activation=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        registry_id,
        result.registry_revision,
        result.activation_id,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}",
    response_model=LexicalRegistryActivationIntentResponse,
    responses=errors,
)
def get_registry_activation_intent(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> LexicalRegistryActivationIntentResponse:
    return read_activation_intent(request.app.state.engine, claims, registry_id, activation_id)


@router.post(
    "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/compatibility-analyses",
    response_model=LexicalRegistryCompatibilityCreationResponse,
    status_code=201,
    responses={**errors, 200: {"model": LexicalRegistryCompatibilityCreationResponse}},
)
def analyze_registry_compatibility(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    analysis: LexicalRegistryCompatibilityRequest,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> LexicalRegistryCompatibilityCreationResponse:
    key = request.headers.get("idempotency-key")
    if key is not None and key != analysis.analysis_id:
        raise AcceptanceError(
            400,
            "INVALID_REQUEST",
            "Idempotency-Key must equal analysis_id when supplied.",
        )
    result = create_compatibility_analysis(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        analysis,
        request.state.request_id,
    )
    response.status_code = 200 if result.duplicate else 201
    logger.info(
        "lexical_registry_compatibility_analyzed tenant=%s registry=%s activation=%s analysis=%s classification=%s duplicate=%s request_id=%s",
        claims.tenant_id,
        registry_id,
        activation_id,
        result.analysis_id,
        result.classification,
        result.duplicate,
        request.state.request_id,
    )
    return result


@router.get(
    "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/compatibility-analyses/{analysis_id}",
    response_model=LexicalRegistryCompatibilityResponse,
    responses=errors,
)
def get_registry_compatibility_analysis(
    registry_id: OpaqueId,
    activation_id: OpaqueId,
    analysis_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> LexicalRegistryCompatibilityResponse:
    return read_compatibility_analysis(
        request.app.state.engine,
        claims,
        registry_id,
        activation_id,
        analysis_id,
    )


@router.post("/v1/contextual-facet-policies/revisions", status_code=201, responses=errors)
def publish_contextual_policy(
    publication: "PolicyPublication",
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> "PolicyResponse":
    from .contextual_facets_store import publish as publish_policy

    key = request.headers.get("idempotency-key")
    if key is not None and key != publication.publication_id:
        raise AcceptanceError(400, "INVALID_REQUEST", "Idempotency-Key must equal publication_id.")
    result = publish_policy(request.app.state.engine, claims, publication, request.state.request_id)
    response.status_code = 200 if result.duplicate else 201
    logger.info(
        "contextual_policy_published tenant=%s compilation=%s revision=%s request_id=%s",
        claims.tenant_id,
        result.compilation_id,
        result.revision,
        request.state.request_id,
    )
    return result


@router.get("/v1/contextual-facet-policies/head", responses=errors)
def get_contextual_policy_head(
    compilation_id: OpaqueId,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> "PolicyResponse":
    from .contextual_facets_store import read

    return read(request.app.state.engine, claims, compilation_id)


@router.get(
    "/v1/contextual-facet-policies/compilations/{compilation_id}/revisions/{revision}",
    responses=errors,
)
def get_contextual_policy_revision(
    compilation_id: OpaqueId,
    revision: Annotated[int, Path(ge=1, le=9223372036854775807)],
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> "PolicyResponse":
    from .contextual_facets_store import read

    return read(request.app.state.engine, claims, compilation_id, revision)
