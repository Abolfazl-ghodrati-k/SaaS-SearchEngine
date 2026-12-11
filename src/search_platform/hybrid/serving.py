"""Public bounded hybrid search with shared serving admission."""

import asyncio

from anyio import from_thread
from sqlalchemy import Engine

from search_platform.accounts.pricing import DEFAULT_SIZE
from search_platform.configuration.hybrid_query import QuerySettings
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.hybrid_search import HybridSearchRequest, HybridSearchResponse
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.contracts.search import SearchItem
from search_platform.hybrid.query_contract import HybridResult
from search_platform.hybrid.query_http import QueryHTTP
from search_platform.hybrid.query_runtime import HybridRetriever
from search_platform.hybrid.serving_store import ServingRepository
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.search.admission import detached_budget, execution_deadline, remaining_seconds
from search_platform.tenancy.authentication import Claims


class HybridSearchService:
    def __init__(self, engine: Engine, settings: Settings) -> None:
        query = QuerySettings.model_validate(
            settings.model_dump(include=set(QuerySettings.model_fields))
        )
        self.engine = engine
        self.settings = settings
        self.repository = ServingRepository(engine, query)
        self.backend = QueryHTTP(settings, query)
        self.retriever = HybridRetriever(self.repository, self.backend, query)

    async def aclose(self) -> None:
        try:
            await self.repository.aclose()
        finally:
            await self.backend.aclose()

    async def _retrieve(self, claims: Claims, request: ProfileSearchRequest) -> HybridResult:
        try:
            async with asyncio.timeout(remaining_seconds()):
                return await self.retriever.search(claims, request)
        except TimeoutError:
            raise AcceptanceError(
                503, "HYBRID_QUERY_DEADLINE", "Hybrid query deadline exceeded.", retryable=True
            ) from None
        except (EngineFailure, ValueError):
            raise AcceptanceError(
                503, "SEARCH_UNAVAILABLE", "Search is temporarily unavailable.", retryable=True
            ) from None

    def search(self, claims: Claims, request: HybridSearchRequest) -> HybridSearchResponse:
        profile = ProfileSearchRequest.model_validate(request.model_dump(exclude_unset=True))
        with execution_deadline(self.settings.search_execution_seconds):
            with detached_budget(self.engine, claims):
                result = from_thread.run(self._retrieve, claims, profile)
        return HybridSearchResponse(
            generation_id=result.generation_id,
            ranking="hybrid" if result.semantic_status == "used" else "lexical",
            items=[
                SearchItem(item_id=item.item_id, title=item.title)
                for item in result.items[: request.size or DEFAULT_SIZE]
            ],
        )
