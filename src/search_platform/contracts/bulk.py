"""Closed resumable NDJSON import metadata."""

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field

from search_platform.contracts.acceptance import Contract, OpaqueId


class BulkCreate(Contract):
    operation_id: OpaqueId
    format: Literal["ndjson"] = "ndjson"
    expected_chunks: Annotated[int, Field(strict=True, ge=0, le=1000)]
    expected_records: Annotated[int, Field(strict=True, ge=0, le=100000)]


class ObjectChunk(Contract):
    object_id: UUID
    checksum: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    record_count: Annotated[int, Field(strict=True, ge=1, le=100)]


class RecordChunk(Contract):
    records: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=100)]
