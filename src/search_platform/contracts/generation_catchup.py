"""Bounded public state for durable generation catch-up."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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
