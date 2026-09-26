"""Versioned generic lexical registry candidate and preview contracts."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from search_platform.contracts.acceptance import OpaqueId

Weight = Annotated[float, Field(gt=0, le=10, allow_inf_nan=False)]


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
    revision: Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]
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
