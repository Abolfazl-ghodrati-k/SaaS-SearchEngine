"""Stable public contract for the first title-only search slice."""

from pydantic import BaseModel, ConfigDict


class SearchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str
    title: str


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[SearchItem]
