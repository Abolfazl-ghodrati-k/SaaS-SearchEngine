"""Closed immutable serving observations and serving-aware compatibility contracts."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.lexical_registry import Contract, PositiveRevision

Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class FixedCatalogRuntime(Contract):
    runtime_contract_schema_version: Literal["1.0"] = "1.0"
    runtime_contract_version: Literal["fixed_catalog_runtime/1.0", "fixed_catalog_runtime/1.1"] = (
        "fixed_catalog_runtime/1.0"
    )
    surface: Literal["catalog"] = "catalog"
    searchable_fields: tuple[Literal["title"]] = ("title",)
    search_mode: Literal["match_default_or"] = "match_default_or"
    query_normalization: Literal["NFC_then_strip_reject_blank"] = "NFC_then_strip_reject_blank"
    query_max_length: Literal[256] = 256
    analyzer: Literal["catalog_text_v1", "catalog_text_v2"] = "catalog_text_v1"
    char_mapping: tuple[Literal["U+200C=>U+0020"]] = ("U+200C=>U+0020",)
    tokenizer: Literal["standard"] = "standard"
    token_filters: tuple[
        Literal["lowercase"],
        Literal["decimal_digit"],
        Literal["arabic_normalization"],
        Literal["persian_normalization"],
    ] = ("lowercase", "decimal_digit", "arabic_normalization", "persian_normalization")
    mandatory_filters: tuple[
        Literal["tenant_id=authenticated_tenant"],
        Literal["lifecycle=active"],
        Literal["searchable=true"],
    ] = ("tenant_id=authenticated_tenant", "lifecycle=active", "searchable=true")
    caller_filters: tuple[()] = ()
    facets: tuple[()] = ()
    caller_sorts: tuple[()] = ()
    sort: tuple[Literal["_score:desc"], Literal["item_id:asc"]] = ("_score:desc", "item_id:asc")
    pagination: Literal["first_page_only_no_cursor"] = "first_page_only_no_cursor"
    public_result_limit: Literal[20] = 20
    internal_max_result_limit: Literal[100] = 100
    visibility: Literal["canonical_active_incarnation_revision_and_visibility_proof"] = (
        "canonical_active_incarnation_revision_and_visibility_proof"
    )
    index_schema: Literal["title-index-v1"] = "title-index-v1"
    dynamic: Literal["strict"] = "strict"
    keyword_fields: tuple[
        Literal["schema_version"],
        Literal["tenant_id"],
        Literal["item_id"],
        Literal["incarnation"],
        Literal["projection_hash"],
        Literal["lifecycle"],
    ] = ("schema_version", "tenant_id", "item_id", "incarnation", "projection_hash", "lifecycle")
    long_fields: tuple[Literal["canonical_revision"], Literal["projection_revision"]] = (
        "canonical_revision",
        "projection_revision",
    )
    numeric_coercion: Literal[False] = False
    boolean_fields: tuple[Literal["searchable"]] = ("searchable",)
    number_of_shards: Literal[1] = 1
    number_of_replicas: Literal[0] = 0


class LegacyRuntimeProvenance(Contract):
    kind: Literal["legacy_fixed_runtime"] = "legacy_fixed_runtime"
    runtime_contract: FixedCatalogRuntime


class CompiledRuntimeProvenance(Contract):
    """Reserved for generations constructed by a future trusted compiled-runtime path."""

    kind: Literal["compiled_registry_runtime"]
    registry_id: OpaqueId
    registry_revision: PositiveRevision
    registry_semantic_digest: Digest
    compilation_id: OpaqueId
    compiler_version: Literal["1.0", "1.1"]
    artifact_schema_version: Literal["1.0"]
    compiled_semantic_digest: Digest


class ServingBaselineRequest(Contract):
    baseline_id: OpaqueId
    generation_id: UUID
    generation_version: PositiveRevision
    generation_epoch: PositiveRevision


class ServingBaselineResponse(ServingBaselineRequest):
    tenant_id: str
    placement_bucket: int
    generation_activated_at: datetime
    baseline_semantic_digest: Digest
    provenance: Annotated[
        LegacyRuntimeProvenance | CompiledRuntimeProvenance, Field(discriminator="kind")
    ]
    principal_id: str
    source_id: str
    request_id: str
    created_at: datetime


class ServingBaselineCreationResponse(ServingBaselineResponse):
    duplicate: bool


class ServingCompatibilityRequest(Contract):
    analysis_id: OpaqueId
    baseline_id: OpaqueId | None = Field(
        description="Exact serving evidence, or explicit null to observe no serving generation."
    )
    compilation_id: OpaqueId


class ServingCompatibilityResponse(ServingCompatibilityRequest):
    tenant_id: str
    activation_id: str
    registry_id: str
    target_revision: int
    target_semantic_digest: Digest
    compiler_version: Literal["1.0", "1.1"]
    artifact_schema_version: Literal["1.0"]
    compiled_semantic_digest: Digest
    baseline_semantic_digest: Digest | None
    baseline_kind: Literal["bootstrap", "legacy_fixed_runtime", "compiled_registry_runtime"]
    serving_fence: Digest
    algorithm_version: Literal["serving-1.0"] = "serving-1.0"
    classification: Literal["initial_configuration", "rebuild_required"]
    policy_reason: Literal["no_serving_generation", "legacy_requires_reconstruction"]
    planning_eligible: bool = Field(
        description="Current fence validity at read time; future planning must recheck under lock."
    )
    principal_id: str
    source_id: str
    request_id: str
    created_at: datetime


class ServingCompatibilityCreationResponse(ServingCompatibilityResponse):
    duplicate: bool
