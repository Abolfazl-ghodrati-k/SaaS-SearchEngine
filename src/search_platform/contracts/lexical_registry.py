"""Versioned generic lexical registry candidate and preview contracts."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from search_platform.contracts.acceptance import OpaqueId

Weight = Annotated[float, Field(gt=0, le=10, allow_inf_nan=False)]
PositiveRevision = Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LexicalField(Contract):
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
    path: Literal["title", "item_id"]
    type: Literal["text", "keyword"]
    searchable: bool = False
    weight: Weight | None = None
    filterable: bool = False
    facetable: bool = False
    facet_bucket_limit: Annotated[int, Field(strict=True, ge=1, le=50)] | None = None
    sortable: bool = False

    @model_validator(mode="after")
    def capabilities_match_supported_path(self) -> "LexicalField":
        expected_type = {"title": "text", "item_id": "keyword"}[self.path]
        if self.type != expected_type:
            raise ValueError(f"{self.path} requires field type {expected_type}")
        if self.type == "text":
            if self.filterable or self.facetable or self.sortable:
                raise ValueError("analyzed text supports lexical search only")
            if self.facet_bucket_limit is not None:
                raise ValueError("facet_bucket_limit requires facetable=true")
            if self.searchable and self.weight is None:
                object.__setattr__(self, "weight", 1.0)
            if not self.searchable and self.weight is not None:
                raise ValueError("weight requires searchable=true")
        else:
            if self.searchable and self.weight is None:
                object.__setattr__(self, "weight", 1.0)
            if not self.searchable and self.weight is not None:
                raise ValueError("weight requires searchable=true")
            if self.facetable and self.facet_bucket_limit is None:
                object.__setattr__(self, "facet_bucket_limit", 10)
            if not self.facetable and self.facet_bucket_limit is not None:
                raise ValueError("facet_bucket_limit requires facetable=true")
        return self


class PaginationPolicy(Contract):
    mode: Literal["cursor"] = "cursor"
    default_size: Annotated[int, Field(strict=True, ge=1, le=100)] = 20
    maximum_size: Annotated[int, Field(strict=True, ge=1, le=100)] = 100

    @model_validator(mode="after")
    def default_within_maximum(self) -> "PaginationPolicy":
        if self.default_size > self.maximum_size:
            raise ValueError("default_size must not exceed maximum_size")
        return self


class LexicalRegistryCandidate(Contract):
    schema_version: Literal["1.0"]
    registry_id: OpaqueId
    revision: PositiveRevision
    surface: Literal["catalog"] = "catalog"
    fields: Annotated[list[LexicalField], Field(min_length=1, max_length=32)]
    pagination: PaginationPolicy = Field(default_factory=PaginationPolicy)

    @model_validator(mode="after")
    def unique_and_searchable(self) -> "LexicalRegistryCandidate":
        names = [field.name for field in self.fields]
        paths = [field.path for field in self.fields]
        if len(names) != len(set(names)):
            raise ValueError("logical field names must be unique")
        if len(paths) != len(set(paths)):
            raise ValueError("field paths must be unique")
        if not any(field.searchable for field in self.fields):
            raise ValueError("at least one searchable field is required")
        return self


class LexicalFieldPreview(Contract):
    name: str
    path: str
    type: Literal["text", "keyword"]
    searchable: bool
    lexical_mode: Literal["analyzed", "exact", "disabled"]
    weight: float | None
    filterable: bool
    filter_operators: list[Literal["equals", "in", "exists"]]
    facetable: bool
    facet_bucket_limit: int | None
    sortable: bool
    sort_directions: list[Literal["asc", "desc"]]


class LexicalRegistryPreview(Contract):
    tenant_id: str
    schema_version: Literal["1.0"]
    registry_id: str
    revision: int
    surface: Literal["catalog"]
    fields: list[LexicalFieldPreview]
    pagination: PaginationPolicy
    deterministic_tie_break: Literal["item_id:asc"] = "item_id:asc"
    registry_digest: str
    persistent: Literal[False] = False


class NormalizedLexicalRegistry(Contract):
    schema_version: Literal["1.0"]
    registry_id: str
    revision: int
    surface: Literal["catalog"]
    fields: list[LexicalFieldPreview]
    pagination: PaginationPolicy
    deterministic_tie_break: Literal["item_id:asc"] = "item_id:asc"


class LexicalRegistryPublicationRequest(Contract):
    publication_id: OpaqueId
    expected_head_revision: PositiveRevision | None
    candidate: LexicalRegistryCandidate


class LexicalRegistryRevisionResponse(Contract):
    tenant_id: str
    registry_id: str
    revision: int
    schema_version: Literal["1.0"]
    surface: Literal["catalog"]
    semantic_digest: str
    normalized_configuration: NormalizedLexicalRegistry
    publication_id: str
    expected_head_revision: int | None
    principal_id: str
    source_id: str
    request_id: str
    published_at: datetime


class LexicalRegistryPublicationResponse(LexicalRegistryRevisionResponse):
    duplicate: bool


class LexicalRegistryHeadResponse(Contract):
    tenant_id: str
    registry_id: str
    revision: int
    schema_version: Literal["1.0"]
    surface: Literal["catalog"]
    semantic_digest: str
    publication_id: str
    published_at: datetime


class LexicalRegistryActivationRequest(Contract):
    activation_id: OpaqueId
    registry_revision: PositiveRevision


class LexicalRegistryActivationIntentResponse(Contract):
    tenant_id: str
    activation_id: str
    registry_id: str
    registry_revision: int
    state: Literal["requested"]
    principal_id: str
    source_id: str
    request_id: str
    created_at: datetime
    updated_at: datetime


class LexicalRegistryActivationCreationResponse(LexicalRegistryActivationIntentResponse):
    duplicate: bool


class LexicalRegistryCompatibilityRequest(Contract):
    analysis_id: OpaqueId
    baseline_revision: PositiveRevision | None


DifferenceValue = str | int | float | bool | None | list[str]


class LexicalRegistryCompatibilityDifference(Contract):
    dimension: Literal["schema", "surface", "field", "pagination", "tie_break"]
    subject: str
    attribute: str
    baseline: DifferenceValue
    target: DifferenceValue
    impact: Literal["query_time", "index_contract", "unsupported"]


class LexicalRegistryCompatibilityResponse(Contract):
    analysis_mode: Literal["registry_comparison"] = "registry_comparison"
    planning_eligible: Literal[False] = False
    tenant_id: str
    analysis_id: str
    activation_id: str
    registry_id: str
    baseline_revision: int | None
    baseline_semantic_digest: str | None
    target_revision: int
    target_semantic_digest: str
    algorithm_version: Literal["1.0"]
    classification: Literal[
        "initial_configuration",
        "no_change",
        "query_compatible",
        "rebuild_required",
        "unsupported",
    ]
    differences: list[LexicalRegistryCompatibilityDifference]
    principal_id: str
    source_id: str
    request_id: str
    created_at: datetime


class LexicalRegistryCompatibilityCreationResponse(LexicalRegistryCompatibilityResponse):
    duplicate: bool


class LexicalRegistryCompilationRequest(Contract):
    compilation_id: OpaqueId


class CompiledPlatformField(Contract):
    path: Literal[
        "schema_version",
        "tenant_id",
        "item_id",
        "incarnation",
        "canonical_revision",
        "projection_revision",
        "projection_hash",
        "lifecycle",
        "searchable",
    ]
    indexed_type: Literal["keyword", "long", "boolean"]
    responsibility: Literal[
        "schema_marker",
        "tenant_isolation",
        "item_identity",
        "incarnation_fence",
        "canonical_revision_fence",
        "projection_revision_fence",
        "projection_integrity",
        "lifecycle_eligibility",
        "search_eligibility",
    ]


class CompiledRegistryField(Contract):
    name: str
    path: Literal["title", "item_id"]
    indexed_type: Literal["text", "keyword"]
    lexical_mode: Literal["analyzed", "exact", "disabled"]
    analyzer: Literal["catalog_text_v1"] | None
    searchable: bool
    boost: float | None
    filterable: bool
    filter_operators: list[Literal["equals", "in", "exists"]]
    facetable: bool
    facet_bucket_limit: int | None
    sortable: bool
    sort_directions: list[Literal["asc", "desc"]]


class CompiledSearchField(Contract):
    name: str
    path: Literal["title", "item_id"]
    query_mode: Literal["match", "term"]
    analyzer: Literal["catalog_text_v1"] | None
    boost: float


class CompiledMandatoryFilter(Contract):
    path: Literal["tenant_id", "lifecycle", "searchable"]
    operator: Literal["term"] = "term"
    value: Literal["authenticated_tenant", "active", True]


class CompiledSearchContract(Contract):
    fields: list[CompiledSearchField]
    mandatory_filters: list[CompiledMandatoryFilter]


class CompiledFilterField(Contract):
    name: str
    path: Literal["item_id"]
    operators: list[Literal["equals", "in", "exists"]]


class CompiledFacetField(Contract):
    name: str
    path: Literal["item_id"]
    bucket_limit: int


class CompiledSortField(Contract):
    name: str
    path: Literal["item_id"]
    directions: list[Literal["asc", "desc"]]


class CompiledSortContract(Contract):
    primary: Literal["_score:desc"] = "_score:desc"
    fields: list[CompiledSortField]
    deterministic_tie_break: Literal["item_id:asc"] = "item_id:asc"


class CompiledPaginationContract(Contract):
    mode: Literal["cursor"]
    mechanism: Literal["pit_search_after"] = "pit_search_after"
    default_size: int
    maximum_size: int


class CompiledAnalyzer(Contract):
    name: Literal["catalog_text_v1"]
    char_filters: list[Literal["zwnj_space"]]
    tokenizer: Literal["standard"]
    token_filters: list[
        Literal["lowercase", "decimal_digit", "arabic_normalization", "persian_normalization"]
    ]


class CompiledIndexSettings(Contract):
    number_of_shards: Literal[1] = 1
    number_of_replicas: Literal[0] = 0
    analyzers: list[CompiledAnalyzer]


class CompiledIndexProperty(Contract):
    path: str
    indexed_type: Literal["keyword", "long", "boolean", "text"]
    indexed: bool
    doc_values: bool
    analyzer: Literal["catalog_text_v1"] | None


class CompiledIndexContract(Contract):
    schema_version: Literal["title-index-v1"] = "title-index-v1"
    dynamic: Literal["strict"] = "strict"
    settings: CompiledIndexSettings
    properties: list[CompiledIndexProperty]


class CompiledLexicalRegistry(Contract):
    artifact_schema_version: Literal["1.0"] = "1.0"
    registry_schema_version: Literal["1.0"]
    surface: Literal["catalog"]
    platform_fields: list[CompiledPlatformField]
    registry_fields: list[CompiledRegistryField]
    search_contract: CompiledSearchContract
    filter_contract: list[CompiledFilterField]
    facet_contract: list[CompiledFacetField]
    sort_contract: CompiledSortContract
    pagination_contract: CompiledPaginationContract
    index_contract: CompiledIndexContract


class LexicalRegistryCompilationResponse(Contract):
    tenant_id: str
    compilation_id: str
    registry_id: str
    registry_revision: int
    registry_semantic_digest: str
    compiler_version: Literal["1.0"]
    artifact_schema_version: Literal["1.0"]
    compiled_semantic_digest: str
    compiled_artifact: CompiledLexicalRegistry
    principal_id: str
    source_id: str
    request_id: str
    created_at: datetime


class LexicalRegistryCompilationCreationResponse(LexicalRegistryCompilationResponse):
    duplicate: bool
