"""Bounded, default-off contracts for the synthetic routing integration SDK."""

import re
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    field_validator,
    model_validator,
)

from search_platform.contracts.contextual_facets import ContextualCursor, ContextualFirst

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_HEADER_FIELDS = 64
MAX_HEADER_BYTES = 16384
ExperimentId = Annotated[
    str, Field(strict=True, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
]
Revision = Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]
Arm = Literal["control", "treatment", "excluded"]
Target = Literal["incumbent", "candidate"]
Reason = Literal["disabled", "bot", "ineligible", "control", "treatment", "continuation", "retry"]
MeasurementReference = Annotated[str, Field(strict=True, min_length=16, max_length=8192)]
ScopeId = Annotated[
    str, Field(strict=True, min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Policy(Contract):
    version: Literal["1.0"] = "1.0"
    revision: Revision
    experiment_id: ExperimentId
    enabled: StrictBool = False
    mode: Literal["aa", "candidate"] = "aa"
    candidate_bps: Annotated[int, Field(strict=True, ge=0, le=10000)] = 0
    session_seconds: Annotated[int, Field(strict=True, ge=60, le=86400)] = 3600
    retention_days: Annotated[int, Field(strict=True, ge=1, le=30)] = 7


class RouteInput(Contract):
    """Eligibility and bot flags are trusted SDK inputs, never HTTP authority."""

    request_id: UUID
    session_id: UUID
    idempotency_key: Annotated[SecretStr, Field(min_length=8, max_length=128, repr=False)]
    search: ContextualFirst | ContextualCursor = Field(repr=False)
    journey_id: UUID | None = None
    eligible: StrictBool = True
    bot: StrictBool = False

    @field_validator("idempotency_key")
    @classmethod
    def safe_billing_key(cls, value: SecretStr) -> SecretStr:
        if re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", value.get_secret_value()) is None:
            raise ValueError("Idempotency key must use the paid-search key alphabet")
        return value

    @model_validator(mode="after")
    def first_or_continuation(self) -> "RouteInput":
        if isinstance(self.search, ContextualCursor) != (self.journey_id is not None):
            raise ValueError("Only a continuation must identify its first-search journey")
        return self


class Decision(Contract):
    """Canonical, retained audit metadata; no query, cursor or raw idempotency key."""

    request_id: UUID
    journey_id: UUID
    tenant_id: ScopeId
    source_id: ScopeId
    session_id: UUID
    experiment_id: ExperimentId
    # Zero identifies the unseeded, disabled SDK fallback; published policies start at one.
    revision: Annotated[int, Field(strict=True, ge=0, le=9223372036854775807)]
    arm: Arm
    target: Target
    bucket: Annotated[int, Field(strict=True, ge=0, le=9999)] | None
    eligible: StrictBool
    reason: Reason
    duplicate: StrictBool = False
    created_at: AwareDatetime
    expires_at: AwareDatetime
    measurement_reference: MeasurementReference | None = Field(default=None, repr=False)

    @field_validator("created_at", "expires_at")
    @classmethod
    def utc_timestamp(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def consistent_assignment(self) -> "Decision":
        if self.expires_at <= self.created_at:
            raise ValueError("Routing expiry must follow creation")
        if self.eligible != (self.arm != "excluded"):
            raise ValueError("Eligibility and assigned arm must agree")
        if (self.bucket is not None) != self.eligible:
            raise ValueError("Only eligible assignments have an allocation bucket")
        if self.arm != "treatment" and self.target != "incumbent":
            raise ValueError("Only treatment can select the candidate")
        return self


class AdapterResponse(Contract):
    """Transport response preserved byte-for-byte without response-content logging."""

    status_code: Annotated[int, Field(strict=True, ge=100, le=599)]
    body: Annotated[bytes, Field(strict=True, max_length=MAX_RESPONSE_BYTES, repr=False)]
    headers: Annotated[
        tuple[tuple[str, str], ...], Field(max_length=MAX_HEADER_FIELDS, repr=False)
    ] = ()

    @field_validator("headers", mode="before")
    @classmethod
    def bounded_http_fields(cls, value: object) -> object:
        if not isinstance(value, (tuple, list)):
            raise ValueError("Response headers must be ordered HTTP fields")
        if len(value) > MAX_HEADER_FIELDS:
            raise ValueError("Too many response header fields")
        total = 0
        token_characters = "!#$%&'*+-.^_`|~"
        for field in value:
            if not isinstance(field, (tuple, list)) or len(field) != 2:
                raise ValueError("Response headers must be ordered HTTP fields")
            name, content = field
            if not isinstance(name, str) or not isinstance(content, str):
                raise ValueError("Response headers must contain text")
            if not 1 <= len(name) <= 128 or any(
                not (character.isascii() and (character.isalnum() or character in token_characters))
                for character in name
            ):
                raise ValueError("Invalid HTTP response header name")
            if len(content) > 8192 or any(
                ord(character) > 255
                or (ord(character) < 32 and character != "\t")
                or ord(character) == 127
                for character in content
            ):
                raise ValueError("Invalid HTTP response header value")
            total += len(name) + len(content) + 4
        if total > MAX_HEADER_BYTES:
            raise ValueError("Response header fields exceed the byte budget")
        return value


class RoutedResponse(Contract):
    response: AdapterResponse
    decision: Decision
    observer_recorded: StrictBool = False
