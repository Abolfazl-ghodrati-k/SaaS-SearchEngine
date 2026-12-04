"""Bounded opt-in search measurement contracts and signed reference claims."""

from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.contextual_facets import ContextualCursor, ContextualFirst

MAX_REFERENCE_BYTES = 8192
Position = Annotated[int, Field(strict=True, ge=1, le=100)]
Digest = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
VersionDigest = Annotated[str, Field(strict=True, pattern=r"^sha256:[0-9a-f]{64}$")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class RegisterSearch(Contract):
    schema_version: Literal["1.0"] = "1.0"
    search_id: UUID
    session_id: UUID
    search: ContextualFirst | ContextualCursor


class EligibleItem(Contract):
    item_id: OpaqueId
    position: Position


class Reference(Contract):
    schema_version: Literal["1.0"] = "1.0"
    kind: Literal["search", "eligible"]
    tenant_id: OpaqueId
    source_id: OpaqueId
    search_id: UUID
    session_id: UUID
    pilot_id: OpaqueId
    variant: OpaqueId
    request_digest: Digest
    issued_at: Annotated[int, Field(strict=True, ge=0)]
    expires_at: Annotated[int, Field(strict=True, ge=0)]
    retention_expires_at: Annotated[int, Field(strict=True, ge=0)]
    generation_id: UUID | None = None
    compiled_semantic_digest: VersionDigest | None = None
    policy_digest: VersionDigest | None = None
    items: Annotated[list[EligibleItem], Field(max_length=100)] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_binding(self) -> "Reference":
        if not self.issued_at < self.expires_at <= self.retention_expires_at:
            raise ValueError("Reference lifetime must fit its original retention boundary")
        if self.kind == "search":
            if (
                any(
                    value is not None
                    for value in (
                        self.generation_id,
                        self.compiled_semantic_digest,
                        self.policy_digest,
                    )
                )
                or self.items
            ):
                raise ValueError("Search reference cannot contain response results")
        elif any(
            value is None
            for value in (self.generation_id, self.compiled_semantic_digest, self.policy_digest)
        ):
            raise ValueError("Eligible results require generation and policy identities")
        if [item.position for item in self.items] != list(range(1, len(self.items) + 1)):
            raise ValueError("Eligible positions must describe the ordered response")
        if len({item.item_id for item in self.items}) != len(self.items):
            raise ValueError("Eligible items must be unique")
        return self


class Event(Contract):
    schema_version: Literal["1.0"] = "1.0"
    event_id: UUID
    event_type: Literal["impression", "click", "cart_add", "purchase"]
    occurred_at: datetime
    reference: Annotated[str, Field(strict=True, min_length=16, max_length=MAX_REFERENCE_BYTES)]
    item_id: OpaqueId
    position: Position
    business_key: UUID | None = None

    @field_validator("occurred_at")
    @classmethod
    def require_aware_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Event timestamp must include a UTC offset")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def valid_business_key(self) -> "Event":
        if (self.event_type == "purchase") != (self.business_key is not None):
            raise ValueError("Only purchases require an opaque order-line business key")
        return self


class EventBatch(Contract):
    events: Annotated[list[Event], Field(min_length=1, max_length=20)]
