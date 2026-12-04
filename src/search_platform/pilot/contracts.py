"""Bounded caller-boundary replay declarations, independent of live serving."""

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from search_platform.evaluation.contracts import Contract, Digest, Identifier, Run, unique

Count = Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]
Unit = Literal["item", "group"]


class QueryPlan(Contract):
    query_id: Identifier
    expected_status: Literal["ok", "error"] = "ok"
    error_null_result: bool = True
    sort: Identifier = "relevance"
    protected_identifiers: list[Identifier] = Field(default_factory=list, max_length=16)
    requested_facets: list[Identifier] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def unique_fields(self) -> Self:
        unique(self.protected_identifiers, "protected identifiers")
        unique(self.requested_facets, "requested facets")
        return self


class ReplayPlan(Contract):
    schema_version: Literal["pilot.replay-plan.v1"] = "pilot.replay-plan.v1"
    context_sha256: Digest
    adapter_boundary: Identifier
    origin: Literal["synthetic", "approved_catalog"]
    eligibility_revision: Identifier
    freshness_context: Identifier
    judgment_guideline_version: Identifier
    primary_metric: Literal["ndcg@10"] = "ndcg@10"
    metric_specification: Literal["persian-commerce-relevance-1.0"] = (
        "persian-commerce-relevance-1.0"
    )
    noninferiority_margin: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] | None = None
    depth: Annotated[int, Field(strict=True, ge=200, le=1000)] = 200
    page_size: Annotated[int, Field(strict=True, ge=1, le=100)] = 20
    max_pages: Annotated[int, Field(strict=True, ge=1, le=100)] = 10
    critical_slices: list[Identifier] = Field(default_factory=list, max_length=32)
    bootstrap_resamples: Annotated[int, Field(strict=True, ge=100, le=10000)] = 2000
    bootstrap_seed: Annotated[int, Field(strict=True, ge=0, le=2**32 - 1)] = 0
    confidence: Annotated[float, Field(gt=0.5, lt=1, allow_inf_nan=False)] = 0.95
    stratum_weights: dict[str, Annotated[float, Field(gt=0, allow_inf_nan=False)]] = Field(
        default_factory=dict, max_length=2
    )
    queries: list[QueryPlan] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def finite_protocol(self) -> Self:
        unique([query.query_id for query in self.queries], "planned query IDs")
        unique(self.critical_slices, "critical slices")
        if self.page_size * self.max_pages < self.depth:
            raise ValueError("page bound must cover the declared retrieval depth")
        return self


class FacetSurface(Contract):
    name: Identifier
    count_unit: Unit
    buckets: dict[Identifier, Count] = Field(default_factory=dict, max_length=1000)
    complete: bool = True


class PageSurface(Contract):
    page_number: Annotated[int, Field(strict=True, ge=1, le=100)]
    request_offset: Annotated[int, Field(strict=True, ge=0, le=9999)]
    item_ids: list[Identifier] = Field(default_factory=list, max_length=100)
    hydrated_ids: list[Identifier] = Field(default_factory=list, max_length=100)
    pinned_ids: list[Identifier] = Field(default_factory=list, max_length=100)
    item_total: Count
    group_total: Count | None = None
    total_unit: Unit = "item"
    facets: list[FacetSurface] = Field(default_factory=list, max_length=16)
    has_next: bool = False

    @model_validator(mode="after")
    def unique_surface(self) -> Self:
        unique(self.item_ids, "page item IDs")
        unique(self.hydrated_ids, "hydrated item IDs")
        unique(self.pinned_ids, "pinned item IDs")
        unique([facet.name for facet in self.facets], "facet names")
        if self.total_unit == "group" and self.group_total is None:
            raise ValueError("group totals need an explicit value")
        return self


class QuerySurface(Contract):
    query_id: Identifier
    status: Literal["ok", "error", "not_run"]
    pages: list[PageSurface] = Field(default_factory=list, max_length=100)
    sort_applied: Identifier = "relevance"
    protected_identifiers_applied: list[Identifier] = Field(default_factory=list, max_length=16)
    constraint_violations: list[Identifier] = Field(default_factory=list, max_length=100)
    context_released: bool = True
    null_result: bool = False
    error_code: Identifier | None = None

    @model_validator(mode="after")
    def result_state(self) -> Self:
        unique(self.protected_identifiers_applied, "applied protected identifiers")
        unique(self.constraint_violations, "constraint violations")
        if self.status == "ok" and (
            not self.pages or self.null_result or self.error_code is not None
        ):
            raise ValueError("successful capture needs pages and cannot be null/error")
        if self.status != "ok" and self.pages:
            raise ValueError("failed/unexecuted captures cannot contain pages")
        if (self.status == "error") != (self.error_code is not None):
            raise ValueError("only failed captures require a redacted error code")
        return self


class ReplayCapture(Contract):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["pilot.replay-capture.v1"] = "pilot.replay-capture.v1"
    capture_method: Literal["external_capture", "synthetic_stub"] = "external_capture"
    plan_sha256: Digest
    adapter_revision: Identifier
    eligibility_revision: Identifier
    freshness_context: Identifier
    ranking: Run
    surfaces: list[QuerySurface] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def matching_queries(self) -> Self:
        unique([surface.query_id for surface in self.surfaces], "surface query IDs")
        if {surface.query_id for surface in self.surfaces} != {
            query.query_id for query in self.ranking.queries
        }:
            raise ValueError("surface captures must match every ranking query exactly once")
        return self


class ScriptedProvider(Contract):
    schema_version: Literal["pilot.scripted-provider.v1"] = "pilot.scripted-provider.v1"
    adapter_revision: Identifier
    engine: Identifier
    engine_revision: Identifier
    configuration_revision: Identifier
    index_generation: Identifier
    surfaces: list[QuerySurface] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def unique_queries(self) -> Self:
        unique([surface.query_id for surface in self.surfaces], "scripted query IDs")
        return self
