"""Private bounded candidate results; no public totals, cursors or billing contract."""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.contracts.profile_search import ProtectedIdentifier
from search_platform.hybrid.vector_contract import VectorTarget


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    tenant_id: Annotated[str, Field(min_length=1, max_length=128)]
    source_id: Annotated[str, Field(min_length=1, max_length=128)]
    item_id: Annotated[str, Field(min_length=1, max_length=128)]
    incarnation: UUID
    projection_revision: Annotated[int, Field(ge=1)]
    projection_hash: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
    score: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    input_sha256: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")] | None = None


@dataclass(frozen=True)
class QueryContext:
    tenant_id: str
    generation_id: UUID
    generation_version: int
    generation_epoch: int
    physical_index: str
    artifact: CompiledLexicalRegistry
    source_ids: tuple[str, ...]
    suppressed_items: tuple[str, ...]
    now: datetime
    target: VectorTarget | None = None
    physical_uuid: str | None = None
    inferred_sku: ProtectedIdentifier | None = None


SemanticWitnessStatus = Literal["current", "stale", "timeout", "unavailable"]


@dataclass(frozen=True)
class Verification:
    lexical: tuple[Candidate, ...]
    semantic: tuple[Candidate, ...]
    titles: dict[str, str]
    semantic_witness: SemanticWitnessStatus = "current"


@dataclass(frozen=True)
class RankedCandidate:
    item_id: str
    title: str
    score: float
    lexical_rank: int | None
    semantic_rank: int | None
    lexical_score: float | None
    semantic_score: float | None


SemanticStatus = Literal[
    "used",
    "disabled",
    "unsupported",
    "unavailable",
    "timeout",
    "empty",
    "stale",
    "below_score_floor",
    "no_lexical_match",
]


@dataclass(frozen=True)
class ScoredItem:
    item_id: str
    score: float


@dataclass(frozen=True)
class QueryDiagnostics:
    space_id: str | None
    semantic_min_score: float
    inferred_sku: bool
    lexical_retrieved: tuple[ScoredItem, ...]
    semantic_retrieved: tuple[ScoredItem, ...]
    semantic_above_floor: tuple[ScoredItem, ...]
    lexical_verified: tuple[ScoredItem, ...]
    semantic_verified: tuple[ScoredItem, ...]


@dataclass(frozen=True)
class HybridResult:
    generation_id: UUID
    items: tuple[RankedCandidate, ...]
    semantic_status: SemanticStatus
    lexical_candidates: int
    semantic_candidates: int
    diagnostics: QueryDiagnostics | None = None
