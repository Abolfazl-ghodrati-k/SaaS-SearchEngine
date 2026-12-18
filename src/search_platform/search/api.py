"""Authenticated public title search endpoint."""

import logging
import sys
from contextlib import nullcontext
from time import perf_counter
from typing import TYPE_CHECKING, Annotated, cast

from fastapi import APIRouter, Depends, Query, Request, Response

from search_platform.accounts.search_billing import BillingKey
from search_platform.canonical_acceptance.api import authenticate, errors, observed_authenticate
from search_platform.contracts.contextual_facets import (
    ContextRelease,
    ContextualCursor,
    ContextualFirst,
    ContextualMoreResponse,
    ContextualSearchResponse,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.hybrid_search import (
    HYBRID_SEARCH_PATH,
    HybridSearchRequest,
    HybridSearchResponse,
)
from search_platform.contracts.profile_search import (
    CursorReleaseRequest,
    ProfileSearchRequest,
    ProfileSearchResponse,
)
from search_platform.contracts.search import SearchResponse
from search_platform.infrastructure.performance import dispatched_route, event, record, timed
from search_platform.measurement.search_route import MeasurementSearchRoute
from search_platform.search.admission import budget, execution_deadline
from search_platform.search.profile import execute, release_cursor
from search_platform.search.scheduling import serving_slot
from search_platform.search.service import search
from search_platform.tenancy.authentication import Claims

if TYPE_CHECKING:
    from search_platform.hybrid.serving import HybridSearchService

router = APIRouter(route_class=MeasurementSearchRoute)
logger = logging.getLogger(__name__)


@router.post("/v1/search/cursors/release", status_code=204, responses=errors)
def close_search_cursor(
    request: Request,
    body: CursorReleaseRequest,
    claims: Annotated[Claims, Depends(authenticate)],
) -> Response:
    if request.query_params:
        raise AcceptanceError(400, "INVALID_SEARCH_REQUEST", "Cursor belongs in the body.")
    if body.cursor.startswith("v3."):
        from search_platform.search.indexed import release

        release(
            request.app.state.engine,
            request.app.state.search_engine,
            request.app.state.settings,
            claims,
            body.cursor,
        )
    else:
        release_cursor(request.app.state.engine, request.app.state.settings, claims, body.cursor)
    return Response(status_code=204)


@router.post("/v1/search", response_model=ProfileSearchResponse, responses=errors)
@timed("handler")
def profile_search(
    request: Request,
    body: ProfileSearchRequest,
    claims: Annotated[Claims, Depends(authenticate)],
    idempotency_key: BillingKey = None,
) -> ProfileSearchResponse:
    if request.query_params:
        raise AcceptanceError(
            400, "INVALID_SEARCH_REQUEST", "Search parameters belong in the body."
        )
    if getattr(request.state, "billing_managed", False) and body.size is None:
        body = body.model_copy(update={"size": request.state.billing_quote["page_size"]})
    result = None
    engine, settings = request.app.state.engine, request.app.state.settings
    if (settings.search_indexed_enabled and body.cursor is None) or (
        body.cursor is not None and body.cursor.startswith("v3.")
    ):
        from search_platform.search.indexed import run

        return run(engine, request.app.state.search_engine, settings, claims, body)
    try:
        with (
            execution_deadline(settings.search_execution_seconds)
            if settings.search_scalable_enabled
            else nullcontext()
        ):
            with (
                serving_slot(engine, claims, settings, building=body.cursor is None)
                if settings.search_scalable_enabled
                else nullcontext()
            ):
                with budget(engine, claims) as connection:
                    result = execute(
                        connection, request.app.state.search_engine, settings, claims, body
                    )
        return result
    except Exception:
        # Admission's final deadline/release can fail after search committed.
        # Reclaim only a newly created cursor that was never returned. An
        # already issued continuation must remain available for safe replay.
        if body.cursor is None and result is not None and result.next_cursor:
            try:
                release_cursor(
                    request.app.state.engine,
                    request.app.state.settings,
                    claims,
                    result.next_cursor,
                )
            except Exception:
                # Revocation or unavailable storage still uses bounded expiry;
                # cleanup failure must not hide the original request failure.
                logger.warning("search_cursor_failure_cleanup_deferred")
        raise


@router.get("/v1/search", response_model=SearchResponse, responses=errors)
def lexical_search(
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
    q: Annotated[str, Query(min_length=1, max_length=256)],
    idempotency_key: BillingKey = None,
) -> SearchResponse:
    if set(request.query_params) != {"q"} or len(request.query_params.getlist("q")) != 1:
        raise AcceptanceError(400, "INVALID_SEARCH_QUERY", "Only one q parameter is supported.")
    if request.app.state.settings.search_indexed_enabled:
        from search_platform.search.indexed import lexical

        return lexical(
            request.app.state.engine,
            request.app.state.search_engine,
            request.app.state.settings,
            claims,
            q,
        )
    with budget(request.app.state.engine, claims) as connection:
        return search(connection, request.app.state.search_engine, claims, q)


@router.post("/v2/search", response_model=ContextualSearchResponse, responses=errors)
@dispatched_route
@timed("handler")
def contextual_search(
    request: Request,
    body: ContextualFirst | ContextualCursor,
    claims: Annotated[Claims, Depends(observed_authenticate)],
    idempotency_key: BillingKey = None,
) -> Response:
    import_cached = "search_platform.search.contextual" in sys.modules
    import_started = perf_counter()
    from search_platform.search.contextual import run

    record("lazy_import", import_started)
    event("lazy_import_cache", import_started, cached=int(import_cached))

    if request.query_params:
        raise AcceptanceError(
            400, "INVALID_SEARCH_REQUEST", "Search parameters belong in the body."
        )
    if (
        isinstance(body, ContextualFirst)
        and getattr(request.state, "billing_managed", False)
        and body.size is None
    ):
        body = body.model_copy(update={"size": request.state.billing_quote["page_size"]})
    return Response(
        run(
            request.app.state.engine,
            request.app.state.search_engine,
            request.app.state.settings,
            claims,
            body,
            ranking=getattr(request.app.state, "category_ranking", None)
            if request.app.state.settings.search_category_ranking_enabled
            else None,
        ),
        media_type="application/json",
    )


@router.post(HYBRID_SEARCH_PATH, response_model=HybridSearchResponse, responses=errors)
def hybrid_search(
    request: Request,
    response: Response,
    body: HybridSearchRequest,
    claims: Annotated[Claims, Depends(authenticate)],
    idempotency_key: BillingKey = None,
) -> HybridSearchResponse:
    service = cast("HybridSearchService", request.app.state.hybrid_search)
    response.headers["Cache-Control"] = "no-store"
    return service.search(claims, body)


@router.post("/v2/search/facets/more", response_model=ContextualMoreResponse, responses=errors)
@dispatched_route
@timed("handler")
def contextual_facet_more(
    request: Request,
    body: ContextualCursor,
    claims: Annotated[Claims, Depends(observed_authenticate)],
    idempotency_key: BillingKey = None,
) -> Response:
    import_cached = "search_platform.search.contextual" in sys.modules
    import_started = perf_counter()
    from search_platform.search.contextual import run

    record("lazy_import", import_started)
    event("lazy_import_cache", import_started, cached=int(import_cached))

    if request.query_params:
        raise AcceptanceError(400, "INVALID_SEARCH_REQUEST", "Facet cursor belongs in the body.")
    return Response(
        run(
            request.app.state.engine,
            request.app.state.search_engine,
            request.app.state.settings,
            claims,
            body,
            facet=True,
        ),
        media_type="application/json",
    )


@router.post("/v2/search/contexts/release", status_code=204, responses=errors)
@dispatched_route
@timed("handler")
def contextual_release(
    request: Request,
    body: ContextRelease,
    claims: Annotated[Claims, Depends(observed_authenticate)],
) -> Response:
    import_cached = "search_platform.search.contextual" in sys.modules
    import_started = perf_counter()
    from search_platform.search.contextual import release

    record("lazy_import", import_started)
    event("lazy_import_cache", import_started, cached=int(import_cached))

    if request.query_params:
        raise AcceptanceError(400, "INVALID_SEARCH_REQUEST", "Context belongs in the body.")
    release(
        request.app.state.engine,
        request.app.state.search_engine,
        request.app.state.settings,
        claims,
        body.context,
    )
    return Response(status_code=204)
