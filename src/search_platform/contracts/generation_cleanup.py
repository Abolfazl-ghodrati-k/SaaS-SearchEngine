"""Closed contract for provenance-bound physical index cleanup."""

from datetime import datetime
from typing import Literal

from search_platform.contracts.acceptance import Contract


class GenerationCleanupRequest(Contract):
    pass


class GenerationCleanupStatus(Contract):
    cleanup_id: str
    tenant_id: str
    generation_id: str
    retirement_id: str | None
    abandonment_id: str | None
    generation_plan_id: str
    physical_index: str
    generation_version: int
    generation_epoch: int
    expected_serving_fence: str
    index_contract_digest: str
    status: Literal["pending", "cleaning", "retry_wait", "cleaned", "invalidated", "failed"]
    attempts: int
    index_uuid: str | None
    last_error_code: str | None
    last_error_message: str | None
    deletion_observation: Literal["deleted", "already_absent"] | None
    requested_at: datetime
    next_attempt_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    duplicate: bool = False
