"""Public contract for durable retained-generation rollback."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from search_platform.contracts.acceptance import Contract
from search_platform.contracts.generation_rebuild import GenerationRebuildBoundary
from search_platform.contracts.lexical_registry import PositiveRevision
from search_platform.contracts.serving_baseline import Digest


class GenerationRollbackRequest(Contract):
    rollback_id: UUID
    target_generation_id: UUID


class GenerationRollbackStatus(Contract):
    rollback_id: str
    tenant_id: str
    target_generation_id: str
    target_generation_version: PositiveRevision
    target_generation_epoch: PositiveRevision
    target_generation_activated_at: datetime
    target_physical_index: str
    target_schema_version: Literal["title-index-v1"]
    generation_plan_id: str
    registry_id: str
    registry_revision: PositiveRevision
    compilation_id: str
    compiled_semantic_digest: Digest
    index_contract_digest: Digest
    prior_activation_id: str
    prior_activation_serving_version: PositiveRevision
    source_generation_id: str
    source_generation_version: PositiveRevision
    source_generation_epoch: PositiveRevision
    source_generation_activated_at: datetime
    expected_serving_fence: Digest
    applicability_boundary: list[GenerationRebuildBoundary]
    applicability_digest: Digest
    status: Literal["pending", "rolling_back", "retry_wait", "rolled_back", "invalidated", "failed"]
    phase: Literal["scan", "drain", "commit", "done"]
    scope_index: int = Field(ge=0)
    cursor_item_id: str
    batch_size: int = Field(ge=1, le=1000)
    processed_count: int = Field(ge=0)
    enqueued_count: int = Field(ge=0)
    requirement_update_count: int = Field(ge=0)
    attempts: int = Field(ge=0)
    next_attempt_at: datetime
    last_error_code: str | None
    index_verified_at: datetime | None
    result_source_generation_version: PositiveRevision | None
    result_target_generation_version: PositiveRevision | None
    result_serving_fence: Digest | None
    requested_principal_id: str
    requested_source_id: str
    requested_request_id: str
    requested_at: datetime
    started_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None
    duplicate: bool = False
