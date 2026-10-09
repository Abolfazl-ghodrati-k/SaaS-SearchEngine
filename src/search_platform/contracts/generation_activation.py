"""Public contracts for legacy and plan-bound generation publication."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from search_platform.contracts.acceptance import Contract
from search_platform.contracts.lexical_registry import PositiveRevision
from search_platform.contracts.serving_baseline import Digest


class GenerationActivationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generation_id: str
    state: Literal["active"]
    activated_at: datetime
    previous_generation_id: str | None
    activation_request_id: str
    status: Literal["activated"]
    duplicate: bool = False


class PlanGenerationActivationRequest(Contract):
    """Intentionally empty: every identity and proof is server-derived."""


class PlanGenerationActivationAttemptRequest(Contract):
    generation_activation_id: UUID
    supersedes_id: UUID | None
    validation_id: UUID


class PlanGenerationActivationStatus(Contract):
    attempt_number: int
    supersedes_id: UUID | None
    is_current: bool
    generation_activation_id: str
    tenant_id: str
    generation_id: str
    generation_plan_id: str
    activation_id: str
    registry_id: str
    registry_revision: PositiveRevision
    compilation_id: str
    compiled_semantic_digest: Digest
    physical_index: str
    generation_version: PositiveRevision
    generation_epoch: PositiveRevision
    schema_version: Literal["title-index-v1"]
    index_contract_digest: Digest
    rebuild_baseline_digest: Digest
    catchup_target_digest: Digest
    validation_id: str
    observation_digest: Digest
    validation_completed_at: datetime
    expected_serving_fence: Digest
    previous_generation_id: str | None
    previous_generation_version: PositiveRevision | None
    previous_generation_epoch: PositiveRevision | None
    status: Literal["pending", "activating", "retry_wait", "active", "invalidated", "failed"]
    attempts: int = Field(ge=0)
    next_attempt_at: datetime
    last_error_code: str | None
    serving_generation_version: PositiveRevision | None
    requested_principal_id: str
    requested_source_id: str
    requested_request_id: str
    created_at: datetime
    updated_at: datetime
    activated_at: datetime | None
    duplicate: bool = False
