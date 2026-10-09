"""Versioned generic lexical registry candidate and preview contracts."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from search_platform.contracts.acceptance import OpaqueId

CatalogPath = Literal[
    "title",
    "item_id",
    "brand_id",
    "brand_name",
    "model_id",
    "model_name",
    "category_ids",
    "taxonomy_ids",
    "group_id",
    "group_key",
    "source_id",
    "source_priority",
    "offers.offer_id",
    "offers.seller_id",
    "offers.market",
    "offers.condition",
    "offers.price_amount",
    "offers.currency",
    "offers.amount_scale",
    "offers.eligible",
    "offers.delivery_days",
    "offers.discount_amount",
    "offers.stock_state",
    "offers.inventory_id",
    "offers.discount_bps",
    "offers.delivery_minutes",
    "offers.payment_methods",
    "offers.delivery_methods",
    "offers.service_area_ids",
    "offers.quantity",
    "offers.quantity_unit",
    "description",
    "identifiers",
    "category_direct_ids",
    "views",
    "sales",
    "popularity",
    "business_score",
    "created_at",
    "attributes.value_ids",
    "attributes.numeric_scaled",
    "attributes.boolean_value",
    "attributes.text",
]
FieldType = Literal["text", "keyword", "long", "boolean"]
FilterOperator = Literal["equals", "in", "exists", "range"]

Weight = Annotated[float, Field(gt=0, le=10, allow_inf_nan=False)]
PositiveRevision = Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AttributeSelection(Contract):
    attribute_key: OpaqueId | None = Field(default=None, exclude_if=lambda value: value is None)
    attribute_unit: OpaqueId | None = Field(default=None, exclude_if=lambda value: value is None)
    attribute_scale: Annotated[int, Field(strict=True, ge=0, le=6)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class LexicalField(AttributeSelection):
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
    path: CatalogPath
    type: FieldType
    searchable: bool = False
    weight: Weight | None = None
    filterable: bool = False
    facetable: bool = False
    facet_bucket_limit: Annotated[int, Field(strict=True, ge=1, le=50)] | None = None
    sortable: bool = False

    @model_validator(mode="after")
    def capabilities_match_supported_path(self) -> "LexicalField":
        from search_platform.catalog.projection import ATTRIBUTE_TYPES, OFFER_TYPES, ROOT_TYPES

        expected_type = {
            "title": "text",
            "item_id": "keyword",
            **ROOT_TYPES,
            **{"offers." + k: v for k, v in OFFER_TYPES.items()},
            **{"attributes." + k: v for k, v in ATTRIBUTE_TYPES.items()},
        }[self.path]
        if self.path.startswith("attributes."):
            if self.attribute_key is None:
                raise ValueError("attribute fields require a configured key")
            if self.path == "attributes.numeric_scaled" and (
                self.attribute_unit is None or self.attribute_scale is None
            ):
                raise ValueError("numeric attributes require exact unit and scale")
            if self.path != "attributes.numeric_scaled" and (
                self.attribute_unit is not None or self.attribute_scale is not None
            ):
                raise ValueError("unit/scale only apply to numeric attributes")
        elif (
            self.attribute_key is not None
            or self.attribute_unit is not None
            or self.attribute_scale is not None
        ):
            raise ValueError("attribute selectors require an attribute path")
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
        if self.searchable and self.type not in ("text", "keyword"):
            raise ValueError("numeric and boolean fields do not support lexical search")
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


class GroupingRecipe(Contract):
    mode: Literal["none", "canonical_group", "canonical_group_attributes"]
    attribute_keys: Annotated[list[OpaqueId], Field(max_length=8)] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_keys(self) -> "GroupingRecipe":
        if len(self.attribute_keys) != len(set(self.attribute_keys)):
            raise ValueError("grouping keys must be unique")
        if (self.mode == "canonical_group_attributes") != bool(self.attribute_keys):
            raise ValueError("only attribute grouping requires categorical keys")
        return self


class LexicalRegistryCandidate(Contract):
    replicas: Annotated[int, Field(strict=True, ge=0, le=2)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    grouping: GroupingRecipe | None = Field(default=None, exclude_if=lambda value: value is None)
    schema_version: Literal["1.0"]
    registry_id: OpaqueId
    revision: PositiveRevision
    surface: Literal["catalog"] = "catalog"
    fields: Annotated[list[LexicalField], Field(min_length=1, max_length=32)]
    pagination: PaginationPolicy = Field(default_factory=PaginationPolicy)

    @model_validator(mode="after")
    def unique_and_searchable(self) -> "LexicalRegistryCandidate":
        names = [field.name for field in self.fields]
        paths = [(field.path, field.attribute_key) for field in self.fields]
        if len(names) != len(set(names)):
            raise ValueError("logical field names must be unique")
        if len(paths) != len(set(paths)):
            raise ValueError("field paths must be unique")
        if not any(field.searchable for field in self.fields):
            raise ValueError("at least one searchable field is required")
        attribute_kinds: dict[str, tuple[str, str | None, int | None]] = {}
        for field in self.fields:
            if field.attribute_key is not None:
                meaning = (field.path, field.attribute_unit, field.attribute_scale)
                previous = attribute_kinds.setdefault(field.attribute_key, meaning)
                if previous != meaning:
                    raise ValueError("one attribute key has one kind, unit and scale per registry")
        selectors = {(f.attribute_key, f.path) for f in self.fields}
        if self.grouping is not None:
            if any(
                (key, "attributes.value_ids") not in selectors
                for key in self.grouping.attribute_keys
            ):
                raise ValueError("grouping keys require registered categorical attributes")
            if self.grouping.mode != "none" and not any(f.path == "group_id" for f in self.fields):
                raise ValueError("grouping requires a registered canonical group field")
        return self


class LexicalFieldPreview(AttributeSelection):
    name: str
    path: str
    type: FieldType
    searchable: bool
    lexical_mode: Literal["analyzed", "exact", "disabled"]
    weight: float | None
    filterable: bool
    filter_operators: list[FilterOperator]
    facetable: bool
    facet_bucket_limit: int | None
    sortable: bool
    sort_directions: list[Literal["asc", "desc"]]


class LexicalRegistryPreview(Contract):
    replicas: Annotated[int, Field(strict=True, ge=0, le=2)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    grouping: GroupingRecipe | None = Field(default=None, exclude_if=lambda value: value is None)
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
    replicas: Annotated[int, Field(strict=True, ge=0, le=2)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    grouping: GroupingRecipe | None = Field(default=None, exclude_if=lambda value: value is None)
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
    dimension: Literal["schema", "surface", "field", "pagination", "tie_break", "grouping"]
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
    compiler_version: Literal["1.0", "1.1"] = "1.1"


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


class CompiledRegistryField(AttributeSelection):
    name: str
    path: CatalogPath
    indexed_type: FieldType
    lexical_mode: Literal["analyzed", "exact", "disabled"]
    analyzer: Literal["catalog_text_v1", "catalog_text_v2"] | None
    searchable: bool
    boost: float | None
    filterable: bool
    filter_operators: list[FilterOperator]
    facetable: bool
    facet_bucket_limit: int | None
    sortable: bool
    sort_directions: list[Literal["asc", "desc"]]


class CompiledSearchField(AttributeSelection):
    name: str
    path: CatalogPath
    query_mode: Literal["match", "term"]
    analyzer: Literal["catalog_text_v1", "catalog_text_v2"] | None
    boost: float


class CompiledMandatoryFilter(Contract):
    path: Literal["tenant_id", "lifecycle", "searchable"]
    operator: Literal["term"] = "term"
    value: Literal["authenticated_tenant", "active", True]


class CompiledSearchContract(Contract):
    fields: list[CompiledSearchField]
    mandatory_filters: list[CompiledMandatoryFilter]


class CompiledFilterField(AttributeSelection):
    name: str
    path: CatalogPath
    operators: list[FilterOperator]


class CompiledFacetField(AttributeSelection):
    name: str
    path: CatalogPath
    bucket_limit: int


class CompiledSortField(AttributeSelection):
    name: str
    path: CatalogPath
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
    name: Literal["catalog_text_v1", "catalog_text_v2"]
    char_filters: list[Literal["zwnj_space", "zwnj_space_v2"]]
    tokenizer: Literal["standard"]
    token_filters: list[
        Literal["lowercase", "decimal_digit", "arabic_normalization", "persian_normalization"]
    ]


class CompiledIndexSettings(Contract):
    number_of_shards: Literal[1] = 1
    number_of_replicas: Annotated[int, Field(strict=True, ge=0, le=2)] = 0
    analyzers: list[CompiledAnalyzer]


class CompiledIndexProperty(Contract):
    path: str
    indexed_type: Literal["keyword", "long", "boolean", "text", "date", "nested", "object"]
    indexed: bool
    doc_values: bool
    analyzer: Literal["catalog_text_v1", "catalog_text_v2"] | None


class CompiledIndexContract(Contract):
    schema_version: Literal["title-index-v1", "catalog-index-v1", "catalog-index-v2"] = (
        "title-index-v1"
    )
    dynamic: Literal["strict"] = "strict"
    settings: CompiledIndexSettings
    properties: list[CompiledIndexProperty]


class CompiledLexicalRegistry(Contract):
    grouping: GroupingRecipe | None = Field(default=None, exclude_if=lambda value: value is None)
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
    compiler_version: Literal["1.0", "1.1"]
    artifact_schema_version: Literal["1.0"]
    compiled_semantic_digest: str
    compiled_artifact: CompiledLexicalRegistry
    principal_id: str
    source_id: str
    request_id: str
    created_at: datetime


class LexicalRegistryCompilationCreationResponse(LexicalRegistryCompilationResponse):
    duplicate: bool
