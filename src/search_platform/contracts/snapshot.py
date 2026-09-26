"""Bounded snapshot staging API contracts."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from search_platform.contracts.acceptance import ItemMetadata, OpaqueId

Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SnapshotCreate(Contract):
    schema_version: Literal["1.0"]
    snapshot_id: OpaqueId
    scope_id: OpaqueId = "items"
    authority_generation: Annotated[int, Field(strict=True, ge=1)]
    scope_epoch: Annotated[int, Field(strict=True, ge=1)]
    expected_mutation_revision: Annotated[int, Field(strict=True, ge=0)]


class SnapshotItem(Contract):
    item_id: OpaqueId
    payload: ItemMetadata


class SnapshotChunk(Contract):
    items: Annotated[list[SnapshotItem], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def unique_items(self) -> "SnapshotChunk":
        if len({item.item_id for item in self.items}) != len(self.items):
            raise ValueError("item_id must be unique within a chunk")
        return self


class SnapshotComplete(Contract):
    expected_chunk_count: Annotated[int, Field(strict=True, ge=1, le=1000)]
    expected_item_count: Annotated[int, Field(strict=True, ge=0, le=100000)]
    manifest_hash: Digest


class ChunkStatus(Contract):
    chunk_number: int
    item_count: int
    content_hash: Digest
    accepted_at: datetime


class SnapshotStatus(Contract):
    snapshot_id: str
    source_id: str
    scope_id: str
    authority_generation: int
    scope_epoch: int
    expected_mutation_revision: int
    status: Literal["receiving", "ready", "failed"]
    duplicate: bool = False
    received_chunk_count: int
    received_item_count: int
    expected_chunk_count: int | None
    expected_item_count: int | None
    manifest_hash: str | None
    failure_reason: str | None
    created_at: datetime
    completed_at: datetime | None
    chunks: list[ChunkStatus]
