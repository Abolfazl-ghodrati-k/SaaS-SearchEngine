import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from search_platform.accounts.api import router as accounts_router
from search_platform.accounts.api_keys import router as api_keys_router
from search_platform.administration.api import router as admin_router
from search_platform.administration.auth_api import router as admin_auth_router
from search_platform.administration.invitation_api import router as admin_invitation_router
from search_platform.administration.setup_api import router as admin_setup_router
from search_platform.canonical_acceptance.api import router as canonical_router
from search_platform.catalog.api import router as catalog_router
from search_platform.catalog.customer_collections import router as customer_collections_router
from search_platform.configuration.api import router as configuration_router
from search_platform.configuration.customer_search_api import router as customer_search_router
from search_platform.configuration.search_tuning_api import router as search_tuning_router
from search_platform.configuration.search_tuning_history_api import (
    router as search_tuning_history_router,
)
from search_platform.configuration.serving_baseline_api import router as serving_baseline_router
from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import ErrorDetail, ErrorResponse, FieldError
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.api import router as indexing_router
from search_platform.indexing.automatic_api import router as automatic_index_router
from search_platform.infrastructure.api_roles import ApiRoleBoundary
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.infrastructure.http_boundary import HttpBoundary
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.infrastructure.slow_requests import SlowRequests
from search_platform.infrastructure.telemetry import HttpMetrics, RequestTelemetry
from search_platform.infrastructure.telemetry import router as telemetry_router
from search_platform.infrastructure.tracing import configure
from search_platform.ingestion.api import router as ingestion_router
from search_platform.measurement.api import router as measurement_router
from search_platform.measurement.receipts import ReceiptQueue
from search_platform.publication.api import router as publication_router
from search_platform.search.api import router as search_router
from search_platform.snapshot.api import router as snapshot_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    engine = build_engine(settings)
    search_engine = None if settings.api_role == "ingestion" else OpenSearch(settings)
    app.state.trace_runtime = configure(settings, settings.api_role)
    app.state.http_metrics = HttpMetrics(settings.performance_diagnostics)
    app.state.settings = settings
    app.state.slow_requests = SlowRequests()
    heartbeat = (
        asyncio.create_task(app.state.slow_requests.heartbeat())
        if settings.search_slow_request_ms or settings.performance_diagnostics
        else None
    )
    app.state.engine = engine
    app.state.search_engine = search_engine
    app.state.measurement_receipts = (
        ReceiptQueue(settings) if settings.measurement_enabled else None
    )
    app.state.hybrid_search = None
    app.state.category_ranking = None
    try:
        if settings.search_category_ranking_enabled and settings.api_role in ("all", "search"):
            from search_platform.category_intelligence.ranking import CategoryRankingService

            assert settings.search_category_ranking_manifest is not None
            app.state.category_ranking = await asyncio.to_thread(
                CategoryRankingService.load, settings.search_category_ranking_manifest
            )
        if settings.search_hybrid_public_enabled and settings.api_role in ("all", "search"):
            from search_platform.hybrid.serving import HybridSearchService

            app.state.hybrid_search = HybridSearchService(engine, settings)
        yield
    finally:
        if app.state.category_ranking is not None:
            await app.state.category_ranking.aclose()
        if app.state.hybrid_search is not None:
            await app.state.hybrid_search.aclose()
        if app.state.measurement_receipts is not None:
            await asyncio.to_thread(app.state.measurement_receipts.close)
        if heartbeat is not None:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        if search_engine is not None:
            search_engine.close()
        engine.dispose()
        if app.state.trace_runtime is not None:
            app.state.trace_runtime.close()


app = FastAPI(title="Search Platform", lifespan=lifespan)
app.add_middleware(ApiRoleBoundary)
app.add_middleware(HttpBoundary)
app.add_middleware(RequestTelemetry)
app.include_router(telemetry_router)
app.include_router(measurement_router)

app.include_router(admin_setup_router)
app.include_router(admin_invitation_router)
app.include_router(admin_auth_router)
app.include_router(admin_router)
app.include_router(accounts_router)
app.include_router(api_keys_router)
app.include_router(canonical_router)
app.include_router(catalog_router)
app.include_router(ingestion_router)
app.include_router(publication_router)
app.include_router(search_router)
app.include_router(snapshot_router)
app.include_router(indexing_router)
app.include_router(automatic_index_router)
app.include_router(configuration_router)
app.include_router(customer_search_router)
app.include_router(customer_collections_router)
app.include_router(search_tuning_router)
app.include_router(search_tuning_history_router)
app.include_router(serving_baseline_router)
logger = logging.getLogger("search_platform.audit")


def error_response(request: Request, status: int, error: ErrorDetail) -> JSONResponse:
    claims = getattr(request.state, "claims", None)
    logger.warning(
        "request_rejected code=%s request_id=%s tenant=%s source=%s",
        error.code,
        request.state.request_id,
        claims.tenant_id if claims else None,
        claims.source_id if claims else None,
    )
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
    if error.retryable:
        headers["Retry-After"] = "1"
    return JSONResponse(
        ErrorResponse(request_id=request.state.request_id, error=error).model_dump(mode="json"),
        status_code=status,
        headers=headers,
    )


@app.exception_handler(AcceptanceError)
async def acceptance_error(request: Request, exc: AcceptanceError) -> JSONResponse:
    return error_response(request, exc.status, exc.error)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Do not echo Pydantic inputs, credentials or unbounded client field names.
    fields = [
        FieldError(
            path="/"
            + "/".join(
                str(x).replace("~", "~0").replace("/", "~1")[:128] for x in issue["loc"][1:]
            ),
            code=issue["type"][:64],
        )
        for issue in exc.errors()[:16]
    ]
    return error_response(
        request,
        400,
        ErrorDetail(
            code="INVALID_REQUEST"
            if any(issue["type"] == "json_invalid" for issue in exc.errors())
            else "SCHEMA_VALIDATION_FAILED",
            message="Request does not match the supported API schema.",
            field_errors=fields,
        ),
    )


@app.exception_handler(SQLAlchemyError)
async def database_failure(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    return error_response(
        request,
        503,
        ErrorDetail(
            code="DURABILITY_UNAVAILABLE",
            message="Canonical durability is unavailable; retry the identical event and body.",
            retryable=True,
            retry_after_ms=1000,
        ),
    )


@app.exception_handler(Exception)
async def internal_failure(request: Request, exc: Exception) -> JSONResponse:
    return error_response(
        request,
        500,
        ErrorDetail(
            code="INTERNAL_FAILURE",
            message="Request failed; retry the identical event and body.",
            retryable=True,
            retry_after_ms=1000,
        ),
    )


@app.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready")
def ready(request: Request) -> JSONResponse:
    try:
        check_database(request.app.state.engine)
    except Exception:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ready"})
