"""Separate serving, ingestion and control HTTP surfaces from the same Core image."""

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from search_platform.contracts.acceptance import ErrorDetail, ErrorResponse
from search_platform.contracts.hybrid_search import HYBRID_SEARCH_PATH


class ApiRoleBoundary:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        role = scope["app"].state.settings.api_role
        path = scope["path"]
        operational = path in ("/health/live", "/health/ready", "/metrics")
        measurement = path == "/v1/measurements" or path.startswith("/v1/measurements/")
        ingestion = any(
            path == prefix or path.startswith(prefix + "/")
            for prefix in ("/v1/canonical", "/v1/catalog", "/v1/snapshots", "/v1/publications")
        )
        search = path in (
            "/v1/search",
            "/v1/search/cursors/release",
            "/v2/search",
            HYBRID_SEARCH_PATH,
            "/v2/search/facets/more",
            "/v2/search/contexts/release",
            "/v1/search-tuning/aliases",
            "/v1/search-tuning/aliases/preview",
            "/v1/search-tuning/aliases/history",
            "/v1/search-tuning/aliases/suggestions/decision",
            "/v1/search-tuning/aliases/suggestions/reset",
        )
        contextual_policy = path == "/v1/contextual-facet-policies" or path.startswith(
            "/v1/contextual-facet-policies/"
        )
        control = contextual_policy or (path.startswith("/v1/") and not ingestion and not search)
        allowed = (
            role == "all"
            or operational
            or measurement
            or (role == "search" and search)
            or (role == "ingestion" and ingestion)
            or (role == "control" and control)
        )
        if not allowed:
            error = ErrorResponse(
                request_id=scope["state"]["request_id"],
                error=ErrorDetail(code="RESOURCE_NOT_FOUND", message="Resource not found."),
            )
            await JSONResponse(error.model_dump(mode="json"), status_code=404)(scope, receive, send)
            return
        await self.app(scope, receive, send)
