"""Public contract for a single bounded page of hybrid candidates."""

from typing import Literal
from uuid import UUID

from pydantic import field_validator

from search_platform.contracts.lexical_registry import Contract
from search_platform.contracts.profile_search import (
    SearchAmountScale,
    SearchCriteria,
    SearchCurrency,
    SearchSize,
)
from search_platform.contracts.search import SearchItem
from search_platform.search.normalization import normalize_query_text

HYBRID_SEARCH_PATH = "/v2/search/hybrid"
HYBRID_SEARCH_ROUTE = "POST " + HYBRID_SEARCH_PATH


class HybridSearchRequest(SearchCriteria):
    size: SearchSize | None = None
    currency: SearchCurrency | None = None
    amount_scale: SearchAmountScale | None = None

    @field_validator("q")
    @classmethod
    def searchable_query(cls, value: str) -> str:
        value.encode("utf-8")
        if not normalize_query_text(value):
            raise ValueError("Query must contain searchable text.")
        return value


class HybridSearchResponse(Contract):
    generation_id: UUID
    result_scope: Literal["bounded_candidates"] = "bounded_candidates"
    ranking: Literal["hybrid", "lexical"]
    items: list[SearchItem]
