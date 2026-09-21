"""Bounded result of an atomic generation serving publication."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class GenerationActivationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generation_id: str
    state: Literal["active"]
    activated_at: datetime
    previous_generation_id: str | None
    activation_request_id: str
    status: Literal["activated"]
    duplicate: bool = False
