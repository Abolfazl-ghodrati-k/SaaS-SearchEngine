"""Closed contracts for generation-bound compiled index construction."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from search_platform.contracts.lexical_registry import Contract, PositiveRevision
from search_platform.contracts.serving_baseline import Digest


class CompiledIndexConstructionRequest(Contract):
    """Intentionally empty: durable generation provenance supplies every input."""


class CompiledIndexConstructionStatus(Contract):
    tenant_id: str
    generation_id: UUID
    generation_plan_id: str
    physical_index: str
    generation_version: PositiveRevision
    generation_epoch: PositiveRevision
    compilation_id: str
    compiler_version: Literal["1.0", "1.1"]
    artifact_schema_version: Literal["1.0"]
    compiled_semantic_digest: Digest
    index_contract_digest: Digest
    status: Literal["pending", "constructing", "retry_wait", "completed", "failed"]
    attempts: int
    last_error_code: str | None
    requested_at: datetime
    started_at: datetime | None
    verified_at: datetime | None
    completed_at: datetime | None
    duplicate: bool = False
