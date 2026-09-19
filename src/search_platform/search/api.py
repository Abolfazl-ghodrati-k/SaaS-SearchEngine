"""Authenticated public title search endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.contracts.search import SearchResponse
from search_platform.search.service import search
from search_platform.tenancy.authentication import Claims

router = APIRouter()


@router.get("/v1/search", response_model=SearchResponse, responses=errors)
def lexical_search(
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
    q: Annotated[str, Query(min_length=1, max_length=256)],
) -> SearchResponse:
    return search(request.app.state.engine, request.app.state.search_engine, claims, q)
