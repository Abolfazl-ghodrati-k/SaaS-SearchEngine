"""Connector-owned source and webhook contracts; never imported by Core."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SourceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=1024)
    active: bool


class Webhook(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(min_length=1, max_length=128)
    item_id: str = Field(min_length=1, max_length=128)
    hint: Literal["changed", "deleted"] = "changed"


class Enumeration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    complete: bool
    items: list[SourceItem]
