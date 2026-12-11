"""Immutable embedding-space identity and scoped capture exchange."""

import math
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from search_platform.evaluation.contracts import Contract, Digest, Identifier, digest, unique


class EmbeddingManifest(Contract):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    schema_version: Literal["1.0"] = "1.0"
    model_id: Identifier
    # Digest of the deployed weights, tokenizer and export package, including quantization.
    artifact_sha256: Digest
    dimensions: Annotated[int, Field(ge=1, le=4096)]
    pooling: Literal["mean", "cls", "last_token"]
    max_tokens: Annotated[int, Field(ge=1, le=8192)]
    query_prefix: Annotated[str, Field(max_length=128)] = "query: "
    passage_prefix: Annotated[str, Field(max_length=128)] = "passage: "
    normalization: Literal["l2"] = "l2"
    recipe_version: Literal["catalog-text-1", "materialized-text-1"] = "catalog-text-1"

    @property
    def space_id(self) -> str:
        return digest(self)


class CapturedVector(Contract):
    id: Identifier
    input_sha256: Digest
    vector: list[Annotated[float, Field(allow_inf_nan=False)]] = Field(
        min_length=1, max_length=4096
    )


class EmbeddingCapture(Contract):
    schema_version: Literal["1.0"] = "1.0"
    context_sha256: Digest
    tenant_id: Identifier
    source_id: Identifier
    manifest: EmbeddingManifest
    products: list[CapturedVector] = Field(min_length=1, max_length=10000)
    queries: list[CapturedVector] = Field(min_length=1, max_length=1000)
    batch_seconds: list[Annotated[float, Field(ge=0, allow_inf_nan=False)]] = Field(
        min_length=1, max_length=11000
    )

    @model_validator(mode="after")
    def compatible_vectors(self) -> Self:
        unique([row.id for row in self.products], "product vectors")
        unique([row.id for row in self.queries], "query vectors")
        for row in (*self.products, *self.queries):
            if len(row.vector) != self.manifest.dimensions:
                raise ValueError("vector dimensions do not match the embedding manifest")
            if not math.isclose(math.hypot(*row.vector), 1.0, rel_tol=1e-5, abs_tol=1e-5):
                raise ValueError("capture vectors must be L2 normalized")
        return self
