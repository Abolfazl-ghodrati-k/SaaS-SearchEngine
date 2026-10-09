"""Bounded public state for durable generation catch-up."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from search_platform.contracts.generation_rebuild import GenerationRebuildBoundary
from search_platform.contracts.lexical_registry import Contract, PositiveRevision
from search_platform.contracts.serving_baseline import Digest


class GenerationCatchupStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation_id: str
    status: Literal["pending", "catching_up", "retry_wait", "caught_up", "superseded", "failed"]
    phase: Literal["capture", "scan", "drain", "converge", "done"]
    pass_count: int = Field(ge=0)
    changed_scope_count: int = Field(ge=0)
    scope_index: int = Field(ge=0)
    cursor_item_id: str
    batch_size: int = Field(ge=1, le=1000)
    processed_count: int = Field(ge=0)
    enqueued_count: int = Field(ge=0)
    requirement_update_count: int = Field(ge=0)
    attempts: int = Field(ge=0)
    next_attempt_at: datetime | None
    last_error_code: str | None
    requested_at: datetime
    started_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None
    duplicate: bool = False


class PlanGenerationCatchupRequest(Contract):
    """Intentionally empty: the server derives the baseline, target, and index."""


class PlanGenerationCatchupAttemptRequest(Contract):
    catchup_id: UUID
    supersedes_id: UUID | None


class PlanGenerationCatchupStatus(Contract):
    catchup_id: UUID
    attempt_number: PositiveRevision
    supersedes_id: UUID | None
    is_current: bool
    tenant_id: str
    generation_id: str
    generation_plan_id: str
    physical_index: str
    generation_version: PositiveRevision
    generation_epoch: PositiveRevision
    schema_version: Literal["title-index-v1"]
    index_contract_digest: Digest
    rebuild_baseline_digest: Digest
    target_digest: Digest
    starting_boundary: list[GenerationRebuildBoundary]
    target_boundary: list[GenerationRebuildBoundary]
    status: Literal["pending", "catching_up", "retry_wait", "caught_up", "superseded", "failed"]
    phase: Literal["capture", "scan", "drain", "converge", "done"]
    pass_count: int = Field(ge=0)
    changed_scope_count: int = Field(ge=0)
    scope_index: int = Field(ge=0)
    cursor_item_id: str
    batch_size: int = Field(ge=1, le=1000)
    processed_count: int = Field(ge=0)
    enqueued_count: int = Field(ge=0)
    requirement_update_count: int = Field(ge=0)
    converged_requirement_count: int = Field(ge=0)
    attempts: int = Field(ge=0)
    next_attempt_at: datetime | None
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
