"""Bounded, source-scoped snapshot-apply operational status contracts."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SnapshotApplyStateCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pending: int = Field(ge=0)
    retry_wait: int = Field(ge=0)
    applying: int = Field(ge=0)
    applied: int = Field(ge=0)
    superseded: int = Field(ge=0)
    failed: int = Field(ge=0)


class SnapshotApplyRecentTerminal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_id: str
    status: Literal["failed", "superseded"]
    completed_at: datetime
    reason_code: str | None


class SnapshotApplyDiagnostics(BaseModel):
    model_config = ConfigDict(extra="forbid")
    counts: SnapshotApplyStateCounts
    oldest_actionable_requested_at: datetime | None
    oldest_actionable_age_seconds: float | None = Field(default=None, ge=0)
    recent_terminal: list[SnapshotApplyRecentTerminal] = Field(max_length=10)
