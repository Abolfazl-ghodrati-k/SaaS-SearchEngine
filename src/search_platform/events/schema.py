"""Versioned internal intent envelope; never a caller-selected canonical mutation."""

import json
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CatalogEvent(BaseModel):
    # Evolution: consumers ignore additive fields within v1; changed meaning or
    # required fields require a new schema version/topic and dual-read rollout.
    model_config = ConfigDict(extra="ignore", frozen=True)
    schema_version: Literal[1]
    event_id: UUID
    tenant_id: str = Field(min_length=1, max_length=128)
    source_id: str = Field(min_length=1, max_length=128)
    event_type: Literal["projection", "fanout", "index"]
    entity_type: str = Field(min_length=1, max_length=64)
    entity_id: str = Field(min_length=1, max_length=128)
    canonical_revision: int = Field(strict=True, gt=0)
    incarnation: UUID
    mutation_at: datetime
    correlation_id: str = Field(min_length=1, max_length=256)
    intent: dict[str, Any]

    @field_validator("schema_version", mode="before")
    @classmethod
    def strict_schema_version(cls, value: Any) -> Any:
        if type(value) is not int or value != 1:
            raise ValueError("Unsupported event schema version")
        return value

    @model_validator(mode="after")
    def bounded_intent(self) -> "CatalogEvent":
        if self.mutation_at.tzinfo is None or len(self.model_dump_json().encode()) > 8192:
            raise ValueError("Unbounded or untimed event")
        if self.event_type in ("projection", "fanout"):
            UUID(str(self.intent.get("work_id")))
        else:
            UUID(str(self.intent.get("generation_id")))
            if (
                type(self.intent.get("projection_revision")) is not int
                or self.intent["projection_revision"] < 1
            ):
                raise ValueError("Invalid projection revision")
        if self.event_type != "fanout" and (
            type(self.intent.get("placement_bucket")) is not int
            or not 0 <= self.intent["placement_bucket"] <= 255
        ):
            raise ValueError("Invalid placement bucket")
        return self

    def partition_key(self) -> bytes:
        return json.dumps(
            [self.tenant_id, self.source_id, self.entity_type, self.entity_id],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()

    @classmethod
    def from_row(cls, row: Any) -> "CatalogEvent":
        return cls.model_validate(
            {
                **{
                    k: row[k]
                    for k in (
                        "event_id",
                        "tenant_id",
                        "source_id",
                        "entity_type",
                        "entity_id",
                        "canonical_revision",
                        "incarnation",
                        "mutation_at",
                        "correlation_id",
                        "intent",
                    )
                },
                "schema_version": 1,
                "event_type": row["origin"],
            }
        )
