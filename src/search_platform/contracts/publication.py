"""Wire contracts for atomic bounded-item publication."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator

from search_platform.contracts.acceptance import Contract, OpaqueId

PositiveFence = Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]


class PublicationScope(Contract):
    scope_id: Literal["items"]
    item_ids: Annotated[list[OpaqueId], Field(min_length=1, max_length=1000)]

    @field_validator("item_ids")
    @classmethod
    def unique_items(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("item_ids must be unique")
        return sorted(value)


class PublicationRequest(Contract):
    schema_version: Literal["1.0"]
    publication_id: OpaqueId
    authority_generation: PositiveFence
    scope_epoch: PositiveFence
    scope: PublicationScope


class PublishedItem(Contract):
    item_id: str
    incarnation: str
    head_revision: int
    domain_revision: int


class PublicationResponse(Contract):
    request_id: str
    publication_id: str
    status: Literal["published"] = "published"
    duplicate: bool
    normalized_hash: str
    authority_generation: int
    scope_epoch: int
    scope_id: str
    published_at: datetime
    items: list[PublishedItem]
