"""Public bounded status for canonical-only generation baseline rebuilds."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from search_platform.contracts.lexical_registry import Contract, PositiveRevision
from search_platform.contracts.serving_baseline import Digest


class GenerationRebuildStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation_id: str
    status: Literal["pending", "rebuilding", "retry_wait", "rebuilt", "superseded", "failed"]
    phase: Literal["scan", "drain", "done"]
    cursor_item_id: str
    batch_size: int = Field(ge=1, le=1000)
    processed_count: int = Field(ge=0)
    enqueued_count: int = Field(ge=0)
    attempts: int = Field(ge=0)
    boundary: list["GenerationRebuildBoundary"]
    last_error_code: str | None
    requested_at: datetime
    started_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None
    duplicate: bool = False


class GenerationRebuildBoundary(BaseModel):
    """Scope snapshot for a future mutation-revision based changed-scope rescan.

    ``mutation_revision`` is an aggregate change counter, not an event offset. Plan-bound
    catch-up uses this persisted vector as its immutable starting boundary.
    """

    model_config = ConfigDict(extra="forbid")
    source_id: str
    scope_id: str
    mutation_revision: int = Field(ge=0)
    authority_generation: int = Field(gt=0)
    scope_epoch: int = Field(gt=0)
    placement_epoch: int = Field(gt=0)


class PlanGenerationRebuildRequest(Contract):
    """Intentionally empty: the server derives every rebuild identity and fence."""


class PlanGenerationRebuildStatus(Contract):
    tenant_id: str
    generation_id: str
    generation_plan_id: str
    physical_index: str
    generation_version: PositiveRevision
    generation_epoch: PositiveRevision
    schema_version: Literal["title-index-v1"]
    index_contract_digest: Digest
    baseline_digest: Digest
    baseline_item_upper_bound: str
    boundary: list[GenerationRebuildBoundary]
    status: Literal["pending", "rebuilding", "retry_wait", "rebuilt", "superseded", "failed"]
    phase: Literal["scan", "drain", "done"]
    cursor_item_id: str
    batch_size: int = Field(ge=1, le=1000)
    processed_count: int = Field(ge=0)
    enqueued_count: int = Field(ge=0)
    populated_count: int = Field(ge=0)
    attempts: int = Field(ge=0)
    last_error_code: str | None
    requested_principal_id: str
    requested_source_id: str
    requested_request_id: str
    requested_at: datetime
    started_at: datetime | None
    index_verified_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None
    duplicate: bool = False
