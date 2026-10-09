"""Closed contract for explicit logical retirement; no physical cleanup."""

from datetime import datetime
from typing import Literal

from search_platform.contracts.acceptance import Contract
from search_platform.contracts.lexical_registry import PositiveRevision
from search_platform.contracts.serving_baseline import Digest


class GenerationRetirementRequest(Contract):
    pass


class GenerationRetirementStatus(Contract):
    retirement_id: str
    tenant_id: str
    generation_id: str
    generation_plan_id: str | None
    physical_index: str
    generation_version: PositiveRevision
    generation_epoch: PositiveRevision
    result_generation_version: PositiveRevision
    result_generation_epoch: PositiveRevision
    source_generation_id: str | None
    expected_serving_fence: Digest
    requested_principal_id: str
    requested_source_id: str
    requested_request_id: str
    retired_at: datetime
    status: Literal["retired"] = "retired"
    duplicate: bool = False
