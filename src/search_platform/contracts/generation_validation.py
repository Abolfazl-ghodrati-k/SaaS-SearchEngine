"""Bounded public state and evidence for durable generation validation."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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
