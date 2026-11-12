"""Strict opt-in contextual policy and request contracts; legacy formats stay unchanged."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictStr, model_validator

from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.lexical_registry import Contract, PositiveRevision
from search_platform.contracts.profile_search import FieldName, ProfileFilter, ProfileSort
from search_platform.contracts.search import SearchItem

Value = StrictStr | StrictBool
Limit = Annotated[int, Field(strict=True, ge=1, le=20)]


class FixedDomain(Contract):
    kind: Literal["fixed"]
    values: Annotated[list[Value], Field(min_length=1, max_length=20)]


class ScopeDomain(Contract):
    kind: Literal["fixed_scopes"]
    scope_ids: Annotated[list[OpaqueId], Field(min_length=1, max_length=20)]


class OpenDomain(Contract):
    kind: Literal["open_keyword"]


class FacetDefinition(Contract):
    id: FieldName
    field: FieldName
    priority: Annotated[int, Field(strict=True, ge=0, le=65535)]
    domain: Annotated[FixedDomain | ScopeDomain | OpenDomain, Field(discriminator="kind")]
    initial_limit: Limit = 10
    browse_size: Annotated[int, Field(strict=True, ge=1, le=50)] = 50


class TaxonomyNode(Contract):
    id: OpaqueId
    parent: OpaqueId | None
    priority: Annotated[int, Field(strict=True, ge=0, le=65535)]


class Taxonomy(Contract):
    id: OpaqueId
    revision: OpaqueId
    nodes: Annotated[list[TaxonomyNode], Field(min_length=1, max_length=256)]


class FacetScope(Contract):
    id: OpaqueId
    root_category_id: OpaqueId
    include_descendants: StrictBool
    profile_id: OpaqueId | None
    attribute_filter_fields: Annotated[list[FieldName], Field(max_length=32)]
    facets: Annotated[list[FacetDefinition], Field(max_length=16)]
    default_facets: Annotated[list[FieldName], Field(max_length=4)]


class PolicyLimits(Contract):
    max_groups: Literal[4] = 4
    max_selected_values: Literal[32] = 32
    max_facet_pages: Literal[41] = 41
    facet_boundary_bytes: Literal[65536] = 65536


class ContextualFacetPolicy(Contract):
    schema_version: Literal["1.0"]
    compilation_id: OpaqueId
    compiled_semantic_digest: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
    revision: PositiveRevision
    taxonomy: Taxonomy | None = None
    category_field: FieldName | None = None
    global_facets: Annotated[list[FacetDefinition], Field(max_length=2)]
    scopes: Annotated[list[FacetScope], Field(max_length=32)] = Field(default_factory=list)
    default_global_facets: Annotated[list[FieldName], Field(max_length=4)]
    limits: PolicyLimits = Field(default_factory=PolicyLimits)


class PolicyPublication(Contract):
    publication_id: OpaqueId
    expected_head_revision: PositiveRevision | None
    candidate: ContextualFacetPolicy


class PolicyResponse(Contract):
    tenant_id: str
    compilation_id: str
    revision: int
    policy_digest: str
    compiler_version: Literal["1.0"]
    bundle: dict[str, object]
    publication_id: str
    expected_head_revision: int | None
    principal_id: str
    source_id: str
    request_id: str
    published_at: datetime
    duplicate: bool = False


class RequestedFacet(Contract):
    id: FieldName
    limit: Limit | None = None


class ContextualFirst(Contract):
    q: Annotated[str, Field(strict=True, min_length=1, max_length=256)]
    filters: Annotated[list[ProfileFilter], Field(max_length=16)] = Field(default_factory=list)
    sort: ProfileSort | None = None
    size: Annotated[int, Field(strict=True, ge=1, le=100)] | None = None
    grouping: Literal["none", "canonical_group"] = "none"
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    amount_scale: Annotated[int, Field(strict=True, ge=0, le=6)] | None = None
    category_scopes: Annotated[list[OpaqueId], Field(max_length=16)] = Field(default_factory=list)
    profile_id: OpaqueId | None = None
    facet_groups: Annotated[list[RequestedFacet], Field(max_length=4)] | None = None
    explore_facets: StrictBool = False

    @model_validator(mode="after")
    def unique(self) -> "ContextualFirst":
        self.q.encode("utf-8")
        if "\x00" in self.q:
            raise ValueError("Query cannot contain NUL")
        ids = [f.id for f in self.facet_groups or []]
        if len(ids) != len(set(ids)) or len(self.category_scopes) != len(set(self.category_scopes)):
            raise ValueError("Duplicate scope or facet")
        return self


class ContextualCursor(Contract):
    cursor: Annotated[str, Field(strict=True, min_length=1, max_length=128)]


class ContextRelease(Contract):
    context: Annotated[str, Field(strict=True, min_length=1, max_length=128)]


ContextualRequest = ContextualFirst | ContextualCursor


class ContextualBucket(Contract):
    value: Value
    count: Annotated[int, Field(strict=True, ge=0)]


class ComputedFacet(Contract):
    id: FieldName
    state: Literal["values", "empty"]
    buckets: Annotated[list[ContextualBucket], Field(max_length=50)]
    selected: Annotated[list[ContextualBucket], Field(max_length=32)]
    count_relation: Literal["eq"]
    count_unit: Literal["item"]
    count_scope: Literal["indexed_pit_matches"]
    filter_semantics: Literal["all_selected"]
    domain_scope: Literal["configured_finite", "matching_indexed_values"]
    order: Literal["configured", "native_key_asc"]
    complete: StrictBool
    completion_reason: Literal[
        "fixed_domain",
        "exhausted",
        "window",
        "page_limit",
        "state_limit",
        "exploration_not_requested",
    ]
    more_cursor: str | None


class FacetAvailability(Contract):
    id: FieldName
    status: Literal["available", "not_requested", "not_applicable"]
    reason: Literal["single_category_required", "profile_unavailable"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )


class ContextIdentity(Contract):
    token: str
    expires_at: str


class PolicyIdentity(Contract):
    revision: int
    digest: str
    taxonomy_revision: str | None = None


class ContextualSearchResponse(Contract):
    contract: Literal["contextual-facets-v1"]
    items: list["SearchItem"]
    selected_offers: dict[str, str]
    item_total: Annotated[int, Field(strict=True, ge=0)]
    group_total: Annotated[int, Field(strict=True, ge=0)] | None
    total_relation: Literal["exact"]
    total_scope: Literal["indexed_pit_matches"]
    total_unit: Literal["item"]
    compiled_semantic_digest: str
    generation_id: str
    policy: PolicyIdentity
    category_scopes: list[str]
    profile_id: str | None
    facets: Annotated[list[ComputedFacet], Field(max_length=4)]
    availability: Annotated[list[FacetAvailability], Field(max_length=16)]
    next_cursor: str | None
    context: ContextIdentity | None


class ContextualMoreResponse(Contract):
    contract: Literal["contextual-facets-v1"]
    policy: PolicyIdentity
    context: ContextIdentity
    facet: ComputedFacet
