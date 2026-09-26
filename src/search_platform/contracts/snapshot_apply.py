"""Public status contract for asynchronous snapshot application."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class SnapshotApplyStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_id: str
    scope_id: str
    authority_generation: int
    scope_epoch: int
    expected_mutation_revision: int
    current_mutation_revision: int
    manifest_hash: str
    status: Literal["pending", "applying", "retry_wait", "applied", "superseded", "failed"]
    phase: Literal["items", "deletes", "done"]
    cursor_item_id: str
    batch_size: int
    created_count: int
    updated_count: int
    unchanged_count: int
    deleted_count: int
    recreated_count: int
    batches_completed: int
    attempts: int
    last_error_code: str | None
    failure_reason: str | None
    requested_at: datetime
    started_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None
    duplicate: bool = False
