"""Bounded public state and evidence for durable generation validation."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from search_platform.contracts.generation_rebuild import GenerationRebuildBoundary
from search_platform.contracts.lexical_registry import Contract, PositiveRevision
from search_platform.contracts.serving_baseline import Digest


class ValidationFailureSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str
    reason: str


class GenerationValidationStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation_id: str
    status: Literal[
        "pending", "validating", "retry_wait", "validated", "stale", "superseded", "failed"
    ]
    phase: Literal[
        "preflight", "reconcile", "aggregate", "query_checks", "performance", "finalize", "done"
    ]
    cursor_item_id: str
    batch_size: int = Field(ge=1, le=1000)
    expected_documents: int = Field(ge=0)
    verified_documents: int = Field(ge=0)
    expected_active: int = Field(ge=0)
    expected_unpublished: int = Field(ge=0)
    expected_tombstoned: int = Field(ge=0)
    missing_documents: int = Field(ge=0)
    stale_revision_count: int = Field(ge=0)
    hash_mismatch_count: int = Field(ge=0)
    lifecycle_mismatch_count: int = Field(ge=0)
    tenant_mismatch_count: int = Field(ge=0)
    unexpected_documents: int = Field(ge=0)
    query_checks_passed: int = Field(ge=0)
    query_checks_failed: int = Field(ge=0)
    visibility_retry_count: int = Field(ge=0)
    max_batch_latency_ms: float = Field(ge=0)
    max_query_latency_ms: float = Field(ge=0)
    failure_samples: list[ValidationFailureSample] = Field(max_length=10)
    attempts: int = Field(ge=0)
    next_attempt_at: datetime | None
    last_error_code: str | None
    requested_at: datetime
    started_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None
    duplicate: bool = False


class PlanGenerationValidationRequest(Contract):
    """Intentionally empty: the server derives provenance and observation D."""


class PlanGenerationValidationAttemptRequest(Contract):
    validation_id: UUID
    supersedes_id: UUID | None
    catchup_id: UUID


class PlanGenerationValidationStatus(Contract):
    catchup_id: UUID
    attempt_number: PositiveRevision
    supersedes_id: UUID | None
    is_current: bool
    serving_fence: Digest
    validation_id: str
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
    observation_digest: Digest
    validation_observation: list[GenerationRebuildBoundary]
    observation_classification: Literal["no_drift", "ordinary_drift", "authority_invalidation"]
    status: Literal[
        "pending", "validating", "retry_wait", "validated", "stale", "superseded", "failed"
    ]
    readiness_result: Literal["passed", "needs_catchup", "invalidated", "failed"] | None
    phase: Literal[
        "preflight", "reconcile", "aggregate", "query_checks", "performance", "finalize", "done"
    ]
    expected_documents: int = Field(ge=0)
    verified_documents: int = Field(ge=0)
    query_checks_passed: int = Field(ge=0)
    query_checks_failed: int = Field(ge=0)
    attempts: int = Field(ge=0)
    next_attempt_at: datetime | None
    last_error_code: str | None
    requested_principal_id: str
    requested_source_id: str
    requested_request_id: str
    requested_at: datetime
    started_at: datetime | None
    index_verified_at: datetime | None
    convergence_verified_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None
    duplicate: bool = False
