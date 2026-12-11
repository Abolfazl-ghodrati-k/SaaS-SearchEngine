"""Bounded requests for a generation's immutable compiled search profile."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from search_platform.contracts.lexical_registry import Contract
from search_platform.contracts.search import SearchItem

FilterString = Annotated[str, Field(strict=True, min_length=1, max_length=128)]
FieldName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


class ProtectedIdentifier(Contract):
    """A caller-declared exact identity value; never normalize or infer its spelling."""

    field: FieldName
    value: Annotated[
        str, Field(strict=True, min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
    ]

    @model_validator(mode="after")
    def valid_unicode(self) -> "ProtectedIdentifier":
        try:
            self.value.encode("utf-8")
        except UnicodeError as exc:
            raise ValueError("Identifier must be valid Unicode") from exc
        return self


ProtectedIdentifiers = Annotated[list[ProtectedIdentifier], Field(max_length=8)]


def unique_identifier_fields(values: list[ProtectedIdentifier]) -> None:
    if len({value.field for value in values}) != len(values):
        raise ValueError("Protected identifier fields must be unique")


Number = Annotated[int, Field(strict=True, ge=-9007199254740991, le=9007199254740991)]


class NumericRange(Contract):
    gt: Number | None = None
    gte: Number | None = None
    lt: Number | None = None
    lte: Number | None = None

    @model_validator(mode="after")
    def bounds(self) -> "NumericRange":
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("range needs numeric bounds")
        if (
            self.gt is not None
            and self.gte is not None
            or self.lt is not None
            and self.lte is not None
        ):
            raise ValueError("range has competing bounds")
        low = self.gt if self.gt is not None else self.gte
        high = self.lt if self.lt is not None else self.lte
        if (
            low is not None
            and high is not None
            and (low > high or low == high and (self.gt is not None or self.lt is not None))
        ):
            raise ValueError("range is empty")
        return self


class ProfileFilter(Contract):
    field: FieldName
    operator: Literal["equals", "in", "exists", "range"]
    value: (
        FilterString
        | Number
        | Annotated[list[FilterString | Number], Field(min_length=1, max_length=100)]
        | Annotated[bool, Field(strict=True)]
        | NumericRange
    )

    @model_validator(mode="after")
    def operator_value(self) -> "ProfileFilter":
        valid = (
            (self.operator == "equals" and type(self.value) in (str, int, bool))
            or (self.operator == "in" and isinstance(self.value, list))
            or (self.operator == "exists" and type(self.value) is bool)
            or (self.operator == "range" and isinstance(self.value, NumericRange))
        )
        if not valid:
            raise ValueError("Filter value does not match its operator")
        return self


class ProfileSort(Contract):
    field: FieldName
    direction: Literal["asc", "desc"]


SearchSize = Annotated[int, Field(strict=True, ge=1, le=100)]
SearchCurrency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
SearchAmountScale = Annotated[int, Field(strict=True, ge=0, le=6)]


class SearchCriteria(Contract):
    q: Annotated[str, Field(strict=True, min_length=1, max_length=256)]
    protected_identifiers: ProtectedIdentifiers = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    filters: Annotated[list[ProfileFilter], Field(max_length=16)] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct_identifiers(self) -> "SearchCriteria":
        unique_identifier_fields(self.protected_identifiers)
        return self


class ProfileSearchRequest(SearchCriteria):
    facets: Annotated[list[FieldName], Field(max_length=16)] = Field(default_factory=list)
    sort: ProfileSort | None = None
    size: SearchSize | None = None
    cursor: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    grouping: Literal["none", "canonical_group"] = "none"
    currency: SearchCurrency | None = None
    amount_scale: SearchAmountScale | None = None

    @model_validator(mode="after")
    def distinct_facets(self) -> "ProfileSearchRequest":
        if len(self.facets) != len(set(self.facets)):
            raise ValueError("Facet names must be unique")
        return self


class CursorReleaseRequest(Contract):
    cursor: Annotated[str, Field(strict=True, min_length=1, max_length=128)]


class FacetBucket(Contract):
    value: str
    count: int


class FacetMetadata(Contract):
    scope: Literal["canonical_verified_pit_matches", "indexed_pit_matches"] = (
        "canonical_verified_pit_matches"
    )
    unit: Literal["item"] = "item"
    relation: Literal["eq"] = "eq"
    complete: bool


class ProfileSearchResponse(Contract):
    items: list[SearchItem]
    group_total: int | None = None
    selected_offers: dict[str, str] = Field(default_factory=dict)
    item_total: int
    total_relation: Literal["exact"] = "exact"
    total_scope: Literal["canonical_verified_pit_matches", "indexed_pit_matches"] = (
        "canonical_verified_pit_matches"
    )
    total_unit: Literal["item"] = "item"
    facets: dict[str, list[FacetBucket]]
    facet_metadata: dict[str, FacetMetadata]
    next_cursor: str | None
    compiled_semantic_digest: str
    generation_id: str
