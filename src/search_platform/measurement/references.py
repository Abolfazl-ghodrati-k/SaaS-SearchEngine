"""Tenant-bound measurement references signed with an independently rotated key ring."""

import base64
import binascii
import hashlib
import hmac
import json
import re
from time import time
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json
from search_platform.measurement.contracts import MAX_REFERENCE_BYTES, Reference
from search_platform.tenancy.authentication import Claims

TOKEN_PART = re.compile(r"^[A-Za-z0-9_-]+$")
KEY_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
SEARCH_REFERENCE_SECONDS = 900


def enabled_for(settings: Settings, claims: Claims) -> bool:
    return (
        settings.measurement_enabled
        and settings.measurement_signing_keys is not None
        and "/" not in claims.tenant_id
        and "/" not in claims.source_id
        and f"{claims.tenant_id}/{claims.source_id}" in settings.measurement_sources
    )


def request_digest(payload: BaseModel | dict[str, Any]) -> str:
    if isinstance(payload, BaseModel):
        payload = payload.model_dump(mode="json", exclude_unset=True)
    try:
        content = canonical_json(payload).encode("utf-8")
    except (ValueError, TypeError, UnicodeError):
        raise AcceptanceError(
            400, "INVALID_MEASUREMENT_REQUEST", "Measurement input must contain valid JSON text."
        ) from None
    return hashlib.sha256(content).hexdigest()


def _keys(settings: Settings) -> dict[str, str]:
    if settings.measurement_signing_keys is None:
        raise AcceptanceError(409, "MEASUREMENT_DISABLED", "Search measurement is disabled.")
    value: dict[str, str] = json.loads(settings.measurement_signing_keys.get_secret_value())
    return value


def _encoded(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _decoded(value: str) -> bytes:
    if not TOKEN_PART.fullmatch(value):
        raise ValueError("Invalid base64url input")
    raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    if _encoded(raw) != value:
        raise ValueError("Noncanonical base64url input")
    return raw


def _valid_lifetime(reference: Reference, settings: Settings) -> bool:
    maximum = (
        SEARCH_REFERENCE_SECONDS
        if reference.kind == "search"
        else settings.measurement_retention_days * 86400
    )
    return (
        0 < reference.expires_at - reference.issued_at <= maximum
        and reference.retention_expires_at - reference.issued_at
        <= settings.measurement_retention_days * 86400
    )


def sign(payload: Reference | dict[str, Any], settings: Settings) -> str:
    if not settings.measurement_enabled:
        raise AcceptanceError(409, "MEASUREMENT_DISABLED", "Search measurement is disabled.")
    try:
        value = payload.model_dump(mode="json") if isinstance(payload, Reference) else payload
        reference = Reference.model_validate(value)
        content = canonical_json(reference.model_dump(mode="json", exclude_none=True)).encode()
    except (ValueError, TypeError, UnicodeError, ValidationError):
        raise AcceptanceError(
            400, "INVALID_MEASUREMENT_REFERENCE", "Measurement reference claims are invalid."
        ) from None
    if not _valid_lifetime(reference, settings):
        raise AcceptanceError(
            400, "INVALID_MEASUREMENT_REFERENCE", "Measurement reference lifetime is invalid."
        )
    keys = _keys(settings)
    key_id = settings.measurement_active_key_id
    if key_id not in keys:
        raise AcceptanceError(
            503, "MEASUREMENT_UNAVAILABLE", "Measurement signing is unavailable.", retryable=True
        )
    body = _encoded(content)
    signed = "m1." + key_id + "." + body
    signature = hmac.new(keys[key_id].encode(), signed.encode("ascii"), hashlib.sha256).digest()
    token = signed + "." + _encoded(signature)
    if len(token) > MAX_REFERENCE_BYTES:
        raise AcceptanceError(
            422, "MEASUREMENT_REFERENCE_LIMIT", "Eligible results exceed the measurement limit."
        )
    return token


def verify(
    token: str,
    kind: Literal["search", "eligible"],
    claims: Claims,
    settings: Settings,
    *,
    now: int | None = None,
) -> Reference:
    if not enabled_for(settings, claims):
        raise AcceptanceError(409, "MEASUREMENT_DISABLED", "Search measurement is disabled.")
    try:
        if len(token) > MAX_REFERENCE_BYTES:
            raise ValueError("Reference too large")
        version, key_id, body, signature = token.split(".")
        if version != "m1" or not KEY_ID.fullmatch(key_id):
            raise ValueError("Unsupported reference envelope")
        keys = _keys(settings)
        if key_id not in keys:
            raise ValueError("Unknown key")
        signed = version + "." + key_id + "." + body
        expected = hmac.new(keys[key_id].encode(), signed.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_decoded(signature), expected):
            raise ValueError("Invalid signature")
        raw = _decoded(body)
        reference = Reference.model_validate_json(raw)
        if canonical_json(reference.model_dump(mode="json", exclude_none=True)).encode() != raw:
            raise ValueError("Noncanonical reference payload")
        current = int(time()) if now is None else now
        if (
            reference.kind != kind
            or reference.tenant_id != claims.tenant_id
            or reference.source_id != claims.source_id
            or reference.pilot_id != settings.measurement_pilot_id
            or not _valid_lifetime(reference, settings)
            or reference.issued_at > current + 30
            or reference.expires_at <= current
        ):
            raise ValueError("Reference binding or lifetime is invalid")
        return reference
    except (ValueError, TypeError, UnicodeError, binascii.Error, ValidationError):
        raise AcceptanceError(
            400, "INVALID_MEASUREMENT_REFERENCE", "Measurement reference is invalid or expired."
        ) from None
