"""Bounded, non-sensitive operational status for one generation rebuild."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class GenerationRebuildBoundarySummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_count: int = Field(ge=0)
    mutation_revision_min: int | None = Field(default=None, ge=0)
    mutation_revision_max: int | None = Field(default=None, ge=0)
    placement_epoch: int = Field(gt=0)


class GenerationRebuildRequirementSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    total: int = Field(ge=0)
    satisfied: int = Field(ge=0)
    remaining: int = Field(ge=0)
    quarantined_or_cancelled: int = Field(ge=0)


class GenerationRebuildLeaseSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool
    expires_at: datetime | None


class GenerationRebuildDiagnostics(BaseModel):
    """One bounded read of a lifecycle-authorized rebuild job."""

    model_config = ConfigDict(extra="forbid")
    generation_id: str
    status: Literal["pending", "rebuilding", "retry_wait", "rebuilt", "superseded", "failed"]
    phase: Literal["scan", "drain", "done"]
    processed_count: int = Field(ge=0)
    enqueued_count: int = Field(ge=0)
    claim_attempt_count: int = Field(ge=0)
    retry_attempt_count: int = Field(ge=0)
    next_attempt_at: datetime | None
    requested_at: datetime
    started_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None
    last_error_code: str | None
    boundary: GenerationRebuildBoundarySummary
    lease: GenerationRebuildLeaseSummary
    requirements: GenerationRebuildRequirementSummary
