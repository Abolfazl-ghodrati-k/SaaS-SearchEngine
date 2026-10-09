"""Authenticated public title search endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest, ProfileSearchResponse
from search_platform.contracts.search import SearchResponse
from search_platform.search.admission import budget
from search_platform.search.profile import execute
from search_platform.search.service import search
from search_platform.tenancy.authentication import Claims

router = APIRouter()


@router.post("/v1/search", response_model=ProfileSearchResponse, responses=errors)
def profile_search(
    request: Request,
    body: ProfileSearchRequest,
    claims: Annotated[Claims, Depends(authenticate)],
) -> ProfileSearchResponse:
    if request.query_params:
        raise AcceptanceError(
            400, "INVALID_SEARCH_REQUEST", "Search parameters belong in the body."
        )
    with budget(request.app.state.engine, claims) as connection:
        return execute(
            connection,
            request.app.state.search_engine,
            request.app.state.settings,
            claims,
            body,
        )


@router.get("/v1/search", response_model=SearchResponse, responses=errors)
def lexical_search(
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
    q: Annotated[str, Query(min_length=1, max_length=256)],
) -> SearchResponse:
    if set(request.query_params) != {"q"} or len(request.query_params.getlist("q")) != 1:
        raise AcceptanceError(400, "INVALID_SEARCH_QUERY", "Only one q parameter is supported.")
    with budget(request.app.state.engine, claims) as connection:
        return search(connection, request.app.state.search_engine, claims, q)
