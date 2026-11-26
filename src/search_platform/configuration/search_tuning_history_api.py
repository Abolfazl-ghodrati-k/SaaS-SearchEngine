"""Authenticated review history, alias restoration and durable suggestion choices."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.configuration.search_tuning_lifecycle import decide, history, reset_decisions
from search_platform.configuration.search_tuning_restore import restore
from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.search_tuning import (
    AliasRestore,
    SuggestionDecision,
    SuggestionReset,
)
from search_platform.tenancy.authentication import Claims

router = APIRouter(prefix="/v1/search-tuning/aliases")


@router.get("/history", responses=errors)
def read_history(
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
    compilation_id: OpaqueId,
    before_revision: Annotated[int | None, Query(ge=1, le=9223372036854775807)] = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
) -> dict[str, Any]:
    return history(request.app.state.engine, claims, compilation_id, before_revision, limit)


@router.post("/restore", responses=errors)
def restore_aliases(
    body: AliasRestore, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, Any]:
    return restore(request.app.state.engine, claims, body, request.state.request_id)


@router.post("/suggestions/decision", responses=errors)
def suggestion_decision(
    body: SuggestionDecision, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, str]:
    return decide(request.app.state.engine, claims, body)


@router.post("/suggestions/reset", responses=errors)
def reset_suggestions(
    body: SuggestionReset, request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, Any]:
    return reset_decisions(request.app.state.engine, claims, body)
