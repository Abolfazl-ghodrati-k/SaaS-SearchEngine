"""Closed contracts for immutable execution-free generation plans."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.lexical_registry import Contract, PositiveRevision
from search_platform.contracts.serving_baseline import Digest


class GenerationPlanRequest(Contract):
    plan_id: OpaqueId
    compatibility_analysis_id: OpaqueId = Field(
        description="Exact serving-aware compatibility analysis; registry-only analyses are invalid."
    )


class GenerationPlanResponse(GenerationPlanRequest):
    tenant_id: str
    registry_id: str
    activation_id: str
    target_revision: PositiveRevision
    target_semantic_digest: Digest
    compilation_id: str
    compiler_version: Literal["1.0", "1.1"]
    artifact_schema_version: Literal["1.0"]
    compiled_semantic_digest: Digest
    compatibility_algorithm_version: Literal["serving-1.0"]
    compatibility_classification: Literal["initial_configuration", "rebuild_required"]
    policy_reason: Literal["no_serving_generation", "legacy_requires_reconstruction"]
    baseline_id: str | None
    baseline_kind: Literal["bootstrap", "legacy_fixed_runtime"]
    baseline_semantic_digest: Digest | None
    serving_history_count: int | None
    serving_fence: Digest
    planning_policy_version: Literal["generation-planning/1.0"]
    transition: Literal["construct_generation"]
    principal_id: str
    source_id: str
    request_id: str
    created_at: datetime


class GenerationPlanCreationResponse(GenerationPlanResponse):
    duplicate: bool


class GenerationConstructionRequest(Contract):
    """Intentionally empty: the immutable plan supplies every semantic input."""


class GenerationConstructionResponse(Contract):
    tenant_id: str
    generation_id: UUID
    generation_plan_id: str
    registry_id: str
    activation_id: str
    target_registry_revision: PositiveRevision
    target_registry_semantic_digest: Digest
    compilation_id: str
    compiler_version: Literal["1.0", "1.1"]
    artifact_schema_version: Literal["1.0"]
    compiled_semantic_digest: Digest
    planning_policy_version: Literal["generation-planning/1.0"]
    planned_transition: Literal["construct_generation"]
    physical_index: str
    schema_version: Literal["title-index-v1"]
    state: Literal["creating", "building", "active", "retained", "retired", "abandoned"]
    version: PositiveRevision
    epoch: PositiveRevision
    principal_id: str
    source_id: str
    request_id: str
    created_at: datetime


class GenerationConstructionCreationResponse(GenerationConstructionResponse):
    duplicate: bool
