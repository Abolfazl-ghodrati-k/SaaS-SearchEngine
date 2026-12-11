"""Hybrid query runtime settings shared by the private SDK and serving API."""

from typing import Annotated

from pydantic import Field, model_validator

from search_platform.configuration.hybrid import HybridSettings

SkuPrefix = Annotated[str, Field(max_length=32, pattern=r"^[A-Z][A-Z0-9]*(-[A-Z0-9]+)*-$")]


class QuerySettings(HybridSettings):
    search_hybrid_query_enabled: bool = False
    search_hybrid_query_timeout_ms: int = Field(default=800, ge=50, le=5000)
    search_hybrid_semantic_timeout_ms: int = Field(default=200, ge=5, le=2500)
    search_hybrid_metadata_timeout_ms: int = Field(default=50, ge=1, le=500)
    search_hybrid_verification_reserve_ms: int = Field(default=100, ge=5, le=1000)
    search_hybrid_query_concurrency: int = Field(default=4, ge=1, le=32)
    search_hybrid_lexical_candidates: int = Field(default=300, ge=1, le=1000)
    search_hybrid_fused_candidates: int = Field(default=300, ge=1, le=1000)
    search_hybrid_rrf_constant: int = Field(default=60, ge=1, le=200)
    search_hybrid_semantic_weight: float = Field(default=0.7, ge=0, le=5, allow_inf_nan=False)
    search_hybrid_semantic_min_score: float = Field(default=0, ge=0, allow_inf_nan=False)
    search_hybrid_require_lexical_match: bool = False
    search_hybrid_lexical_min_terms: int = Field(default=1, ge=1, le=3)
    search_hybrid_exact_sku_prefixes: list[SkuPrefix] = Field(default_factory=list, max_length=16)
    search_hybrid_verification_bytes: int = Field(default=4194304, ge=65536, le=8388608)

    @model_validator(mode="after")
    def query_configuration(self) -> "QuerySettings":
        if self.search_hybrid_query_enabled and (
            not self.search_hybrid_enabled or not self.search_hybrid_vector_enabled
        ):
            raise ValueError("Query fusion requires enabled hybrid and vector switches")
        if self.search_hybrid_verification_reserve_ms >= self.search_hybrid_query_timeout_ms:
            raise ValueError("Verification reserve must fit within the request deadline")
        if (
            self.search_hybrid_metadata_timeout_ms
            >= self.search_hybrid_query_timeout_ms - self.search_hybrid_verification_reserve_ms
        ):
            raise ValueError("Optional metadata wait must fit before the verification reserve")
        return self
