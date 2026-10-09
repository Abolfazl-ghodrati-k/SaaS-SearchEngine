"""Bounded canonical item mutation and receipt contracts."""

import unicodedata
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

if TYPE_CHECKING:
    from search_platform.contracts.catalog import ItemCatalog

OpaqueId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")]
Revision = Annotated[int, Field(strict=True, ge=0, le=9223372036854775807)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateEntity(Contract):
    type: Literal["item"]
    id: OpaqueId


class Ordering(Contract):
    mode: Literal["platform_cas"]
    expected_head_revision: Revision
    expected_domain_revision: Revision


class NativeOrdering(Contract):
    mode: Literal["native"]
    source_version: Revision
    expected_head_revision: Revision = 0
    expected_domain_revision: Revision = 0


class ItemMetadata(Contract):
    catalog: "ItemCatalog | None" = Field(default=None, exclude_if=lambda value: value is None)

    title: str = Field(min_length=1, max_length=1024, pattern=r"^[^\x00]+$")

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        return unicodedata.normalize("NFC", value)


class ItemPatch(Contract):
    catalog: "ItemCatalog | None" = None

    title: str | None = Field(default=None, min_length=1, max_length=1024, pattern=r"^[^\x00]+$")

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str | None) -> str | None:
        return None if value is None else unicodedata.normalize("NFC", value)


class ItemVisibility(Contract):
    active: bool


class Trace(Contract):
    connector_run_id: OpaqueId | None = None


class MutationBase(Contract):
    schema_version: Literal["1.0"]
    event_id: OpaqueId
    source_id: OpaqueId
    tenant_id: OpaqueId | None = None
    entity: CreateEntity
    domain: Literal["metadata", "lifecycle"]
    authority_generation: Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]
    scope_epoch: Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]
    ordering: Annotated[Ordering | NativeOrdering, Field(discriminator="mode")]
    observed_at: AwareDatetime
    trace: Trace | None = None

    @field_validator("observed_at")
    @classmethod
    def utc_timestamp(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)


class ItemCreate(MutationBase):
    domain: Literal["metadata"]
    operation: Literal["create"]
    payload: ItemMetadata


class ExistingMutation(MutationBase):
    incarnation: UUID


class ItemReplace(ExistingMutation):
    domain: Literal["metadata"]
    operation: Literal["replace"]
    payload: ItemMetadata


class ItemPatchMutation(ExistingMutation):
    domain: Literal["metadata"]
    operation: Literal["patch"]
    field_mask: Annotated[list[Literal["title", "catalog"]], Field(min_length=1, max_length=16)]
    payload: ItemPatch

    @model_validator(mode="after")
    def exact_mask(self) -> "ItemPatchMutation":
        mask = set(self.field_mask)
        supplied = self.payload.model_fields_set
        if len(mask) != len(self.field_mask) or mask != supplied:
            raise ValueError("field_mask must exactly name supplied patch fields")
        if "title" in self.payload.model_fields_set and self.payload.title is None:
            raise ValueError("title is not nullable")
        return self


class ItemSetVisibility(ExistingMutation):
    domain: Literal["lifecycle"]
    operation: Literal["set_visibility"]
    payload: ItemVisibility


class ItemDelete(ExistingMutation):
    domain: Literal["metadata"]
    operation: Literal["delete"]


class ItemRecreate(ExistingMutation):
    domain: Literal["metadata"]
    operation: Literal["recreate"]
    payload: ItemMetadata


ItemMutation = Annotated[
    ItemCreate | ItemReplace | ItemPatchMutation | ItemSetVisibility | ItemDelete | ItemRecreate,
    Field(discriminator="operation"),
]


class AcceptedEntity(CreateEntity):
    incarnation: str


class AcceptanceResult(Contract):
    head_revision: int
    domain_revision: int
    projection_revision: None = None
    scope_epoch: int


class AcceptanceResponse(Contract):
    request_id: str
    receipt_id: str
    status: Literal["accepted"] = "accepted"
    duplicate: bool
    normalized_hash: str
    entity: AcceptedEntity
    result: AcceptanceResult
    progress_url: str
    accepted_at: datetime


class ReceiptResult(Contract):
    head_revision: int
    domain_revision: int
    incarnation: str


class ProjectionProgress(Contract):
    status: Literal["pending", "processing", "retry_wait", "complete", "superseded"] = "pending"
    revision: int | None = None
    completed_at: datetime | None = None
    last_error_code: str | None = None


class IndexProgress(Contract):
    status: Literal["pending", "indexed", "visible"] = "pending"
    required_generations: list[str] = Field(default_factory=list)
    completed_generations: list[str] = Field(default_factory=list)
    visible_at: datetime | None = None


class ReceiptResponse(Contract):
    receipt_id: str
    event_id: str
    source_id: str
    normalized_hash: str
    acceptance: Literal["accepted"] = "accepted"
    projection: ProjectionProgress = Field(default_factory=ProjectionProgress)
    indexing: IndexProgress = Field(default_factory=IndexProgress)
    result: ReceiptResult
    error: None = None


class FieldError(Contract):
    path: str
    code: str


class ErrorDetail(Contract):
    code: str
    message: str
    retryable: bool = False
    retry_after_ms: int | None = None
    field_errors: list[FieldError] = Field(default_factory=list)
    details: dict[str, str | int] = Field(default_factory=dict)
    operation_id: None = None
    receipt_id: str | None = None


class ErrorResponse(Contract):
    request_id: str
    error: ErrorDetail


from search_platform.contracts.catalog import ItemCatalog  # noqa: E402

ItemMetadata.model_rebuild()
ItemPatch.model_rebuild()
