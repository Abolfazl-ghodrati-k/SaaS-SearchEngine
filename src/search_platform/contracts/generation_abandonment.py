"""Explicit, terminal abandonment of a never-served plan-bound generation."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from search_platform.contracts.acceptance import Contract


class GenerationAbandonmentRequest(Contract):
    abandonment_id: UUID
    reason: Literal[
        "operator_stopped", "plan_inapplicable", "intent_superseded", "provenance_invalid"
    ]


class GenerationAbandonmentStatus(GenerationAbandonmentRequest):
    tenant_id: str
    generation_id: UUID
    generation_plan_id: str
    physical_index: str
    result_generation_version: int
    result_generation_epoch: int
    expected_serving_fence: str
    requested_principal_id: str
    requested_source_id: str
    requested_request_id: str
    abandoned_at: datetime
    duplicate: bool = False
