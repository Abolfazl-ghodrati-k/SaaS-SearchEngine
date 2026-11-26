"""Tenant-owned alias configuration and bounded, non-paginated comparison."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.contextual_facets import ContextualFirst, QueryAliasRule
from search_platform.contracts.lexical_registry import Contract, PositiveRevision
from search_platform.contracts.profile_search import FieldName, ProfileFilter, ProtectedIdentifiers


class AliasPublication(Contract):
    publication_id: OpaqueId
    compilation_id: OpaqueId
    expected_head_revision: PositiveRevision | None
    rules: Annotated[list[QueryAliasRule], Field(max_length=256)]


class AliasPreparation(Contract):
    publication_id: OpaqueId
    compilation_id: OpaqueId
    expected_head_revision: None = None


class AliasRestore(Contract):
    publication_id: OpaqueId
    compilation_id: OpaqueId
    expected_head_revision: PositiveRevision
    target_revision: PositiveRevision


class SuggestionDecision(Contract):
    compilation_id: OpaqueId
    suggestion_id: FieldName
    decision: Literal["dismissed", "pending"]


class SuggestionReset(Contract):
    compilation_id: OpaqueId


class AliasPreview(Contract):
    compilation_id: OpaqueId
    q: Annotated[str, Field(strict=True, min_length=1, max_length=256)]
    rule: QueryAliasRule
    filters: Annotated[list[ProfileFilter], Field(max_length=16)] = Field(default_factory=list)
    protected_identifiers: ProtectedIdentifiers = Field(default_factory=list)
    category_scopes: Annotated[list[OpaqueId], Field(max_length=16)] = Field(default_factory=list)
    profile_id: OpaqueId | None = None
    mode: Literal["positive", "negative"] = "positive"

    @model_validator(mode="after")
    def valid_search(self) -> "AliasPreview":
        self.search_request()
        return self

    def search_request(self, size: int = 5) -> ContextualFirst:
        return ContextualFirst.model_validate(
            {
                **self.model_dump(mode="json", exclude={"rule", "compilation_id", "mode"}),
                "size": size,
                "facet_groups": [],
                "explore_facets": False,
            }
        )
