"""Strict opt-in contextual policy and request contracts; legacy formats stay unchanged."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictStr, model_validator

from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.lexical_registry import Contract, PositiveRevision
from search_platform.contracts.profile_search import (
    FieldName,
    ProfileFilter,
    ProfileSort,
    ProtectedIdentifiers,
    unique_identifier_fields,
)
from search_platform.contracts.search import SearchItem
from search_platform.contracts.text_matching import TextMatching, TextMode, validate_text_mode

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


AliasText = Annotated[str, Field(strict=True, min_length=1, max_length=128)]


class QueryAliasRule(Contract):
    """A reviewed, directional word or phrase mapping; never an identifier rewrite."""

    id: FieldName
    source: AliasText
    alternatives: Annotated[list[AliasText], Field(min_length=1, max_length=2)]
    review_reference: Annotated[str, Field(strict=True, min_length=1, max_length=128)] | None = (
        Field(default=None, exclude_if=lambda value: value is None)
    )


class ContextualFacetPolicy(Contract):
    schema_version: Literal["1.0", "1.1"]
    compilation_id: OpaqueId
    compiled_semantic_digest: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
    revision: PositiveRevision
    taxonomy: Taxonomy | None = None
    category_field: FieldName | None = None
    global_facets: Annotated[list[FacetDefinition], Field(max_length=2)]
    scopes: Annotated[list[FacetScope], Field(max_length=32)] = Field(default_factory=list)
    default_global_facets: Annotated[list[FieldName], Field(max_length=4)]
    limits: PolicyLimits = Field(default_factory=PolicyLimits)
    query_aliases: Annotated[list[QueryAliasRule], Field(max_length=256)] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )

    @model_validator(mode="after")
    def alias_version(self) -> "ContextualFacetPolicy":
        if self.schema_version == "1.0" and self.query_aliases:
            raise ValueError("Query aliases require contextual policy schema 1.1")
        return self


class PolicyPublication(Contract):
    publication_id: OpaqueId
    expected_head_revision: PositiveRevision | None
    candidate: ContextualFacetPolicy


class PolicyResponse(Contract):
    tenant_id: str
    compilation_id: str
    revision: int
    policy_digest: str
    compiler_version: Literal["1.0", "1.1"]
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
    protected_identifiers: ProtectedIdentifiers = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    filters: Annotated[list[ProfileFilter], Field(max_length=16)] = Field(default_factory=list)
    sort: ProfileSort | None = None
    size: Annotated[int, Field(strict=True, ge=1, le=100)] | None = None
    grouping: Literal["none", "canonical_group"] = "none"
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    amount_scale: Annotated[int, Field(strict=True, ge=0, le=6)] | None = None
    category_scopes: Annotated[list[OpaqueId], Field(max_length=16)] = Field(default_factory=list)
    category_choice: OpaqueId | None = Field(default=None, exclude_if=lambda value: value is None)
    profile_id: OpaqueId | None = None
    facet_groups: Annotated[list[RequestedFacet], Field(max_length=4)] | None = None
    explore_facets: StrictBool = False
    suggest_corrections: StrictBool = Field(default=False, exclude_if=lambda value: not value)
    text_mode: TextMode = Field(default="any_words", exclude_if=lambda value: value == "any_words")

    @model_validator(mode="after")
    def unique(self) -> "ContextualFirst":
        unique_identifier_fields(self.protected_identifiers)
        if self.category_choice is not None and (
            self.category_scopes
            or self.profile_id is not None
            or self.protected_identifiers
            or self.sort is not None
            or self.grouping != "none"
            or self.text_mode != "any_words"
        ):
            raise ValueError("A suggested category requires the original unscoped relevance query")
        self.q.encode("utf-8")
        if "\x00" in self.q:
            raise ValueError("Query cannot contain NUL")
        validate_text_mode(self.q, self.text_mode, bool(self.protected_identifiers))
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


class QueryInterpretation(Contract):
    original_query: str
    expanded_queries: Annotated[list[str], Field(min_length=1, max_length=2)]
    alias_rule_ids: Annotated[list[FieldName], Field(min_length=1, max_length=8)]


class QueryCorrectionSuggestion(Contract):
    q: Annotated[str, Field(strict=True, min_length=1, max_length=256)]
    original: Annotated[str, Field(strict=True, min_length=4, max_length=32)]
    replacement: Annotated[str, Field(strict=True, min_length=4, max_length=32)]


CorrectionReason = Literal[
    "unique_single_edit",
    "results_present",
    "protected_query",
    "unsupported_query",
    "candidate_limit",
    "ambiguous",
    "no_candidate",
]


class QueryCorrection(Contract):
    status: Literal["suggested", "abstained"]
    reason: CorrectionReason
    automatic: Literal[False] = False
    suggestions: Annotated[list[QueryCorrectionSuggestion], Field(max_length=2)]

    @model_validator(mode="after")
    def consistent(self) -> "QueryCorrection":
        suggested = self.status == "suggested"
        if suggested != bool(self.suggestions) or suggested != (
            self.reason == "unique_single_edit"
        ):
            raise ValueError("Correction status, reason and suggestions must agree")
        if len({suggestion.q for suggestion in self.suggestions}) != len(self.suggestions):
            raise ValueError("Correction suggestions must be unique")
        if any(suggestion.original == suggestion.replacement for suggestion in self.suggestions):
            raise ValueError("Correction must change its original word")
        return self


class SearchExplanation(Contract):
    """Bounded evidence about the accepted first search and its exact total."""

    version: Literal["1.0"] = "1.0"
    text_mode: TextMode
    text_role: Literal["eligibility", "ranking"]
    analyzed_matching: StrictBool
    aliases_applied: StrictBool
    protected_identifiers: StrictBool
    structured_filters: StrictBool
    category_scope: StrictBool
    outcome: Literal["matches", "empty"]
    correction_reason: Literal["not_requested"] | CorrectionReason


class CategorySuggestion(Contract):
    category_id: OpaqueId
    label: Annotated[StrictStr, Field(min_length=1, max_length=515)]
    count: Annotated[int, Field(strict=True, gt=0)]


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
    category_choice: OpaqueId | None = Field(default=None, exclude_if=lambda value: value is None)
    category_suggestions: (
        Annotated[list[CategorySuggestion], Field(min_length=2, max_length=3)] | None
    ) = Field(default=None, exclude_if=lambda value: value is None)
    profile_id: str | None
    facets: Annotated[list[ComputedFacet], Field(max_length=4)]
    availability: Annotated[list[FacetAvailability], Field(max_length=16)]
    next_cursor: str | None
    context: ContextIdentity | None
    query_interpretation: QueryInterpretation | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    query_correction: QueryCorrection | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    text_matching: TextMatching | None = Field(default=None, exclude_if=lambda value: value is None)
    search_explanation: SearchExplanation | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class ContextualMoreResponse(Contract):
    contract: Literal["contextual-facets-v1"]
    policy: PolicyIdentity
    context: ContextIdentity
    facet: ComputedFacet
