"""Measurement reference integrity, rotation, privacy boundaries, and event inputs."""

import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr, ValidationError

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.measurement.contracts import Event, Reference, RegisterSearch
from search_platform.measurement.references import enabled_for, request_digest, sign, verify
from search_platform.tenancy.authentication import Claims

NOW = 2000000000
OLD_KEY = "old-measurement-key-with-at-least-32-bytes"
NEW_KEY = "new-measurement-key-with-at-least-32-bytes"


def settings(**overrides):
    values = {
        "database_url": "postgresql+psycopg://unused:unused@127.0.0.1/unused",
        "auth_signing_key": "unit-auth-signing-key-with-at-least-32-bytes",
        "measurement_enabled": True,
        "measurement_signing_keys": SecretStr(json.dumps({"old": OLD_KEY})),
        "measurement_active_key_id": "old",
        "measurement_sources": ["tenant-a/catalog", "tenant-b/catalog", "tenant-a/other"],
    }
    return Settings(**(values | overrides))


def claims(**overrides):
    values = {
        "sub": "owner",
        "tenant_id": "tenant-a",
        "source_id": "catalog",
        "credential_version": 1,
        "iat": NOW,
        "nbf": NOW,
        "exp": NOW + 900,
    }
    return Claims.model_validate(values | overrides)


def payload(**overrides):
    values = {
        "kind": "search",
        "tenant_id": "tenant-a",
        "source_id": "catalog",
        "search_id": str(uuid4()),
        "session_id": str(uuid4()),
        "pilot_id": "synthetic-pilot",
        "variant": "baseline",
        "request_digest": request_digest({"q": "کفش", "size": 2}),
        "issued_at": NOW,
        "expires_at": NOW + 900,
        "retention_expires_at": NOW + 7 * 86400,
    }
    if overrides.get("kind") == "eligible":
        values.update(
            compiled_semantic_digest="sha256:" + "a" * 64, policy_digest="sha256:" + "b" * 64
        )
    return values | overrides


def encoded(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def forged_payload(raw):
    prefix = "m1.old." + encoded(raw)
    digest = hmac.new(OLD_KEY.encode(), prefix.encode(), hashlib.sha256).digest()
    return prefix + "." + encoded(digest)


def event(**overrides):
    values = {
        "event_id": str(uuid4()),
        "event_type": "impression",
        "occurred_at": "2033-05-18T07:03:20+03:30",
        "reference": "m1.synthetic." + "x" * 32,
        "item_id": "item-1",
        "position": 1,
    }
    return values | overrides


def test_search_reference_round_trip_binds_request_and_opaque_assignment():
    original = payload()
    token = sign(original, settings())
    parsed = verify(token, "search", claims(), settings(), now=NOW)
    assert parsed.search_id == UUID(original["search_id"])
    assert parsed.session_id == UUID(original["session_id"])
    assert parsed.request_digest == original["request_digest"]
    assert parsed.retention_expires_at == original["retention_expires_at"]
    assert parsed.items == [] and parsed.generation_id is None
    assert "کفش" not in token


def test_eligible_reference_preserves_exact_order_and_generation():
    generation = uuid4()
    original = payload(
        kind="eligible",
        generation_id=str(generation),
        expires_at=NOW + 7 * 86400,
        items=[{"item_id": "one", "position": 1}, {"item_id": "two", "position": 2}],
    )
    parsed = verify(sign(original, settings()), "eligible", claims(), settings(), now=NOW)
    assert parsed.generation_id == generation
    assert parsed.compiled_semantic_digest == original["compiled_semantic_digest"]
    assert parsed.policy_digest == original["policy_digest"]
    assert [(item.item_id, item.position) for item in parsed.items] == [("one", 1), ("two", 2)]


@pytest.mark.parametrize("missing", ["generation_id", "compiled_semantic_digest", "policy_digest"])
def test_eligible_reference_requires_response_version_identities(missing):
    value = payload(kind="eligible", generation_id=str(uuid4()))
    value.pop(missing)
    with pytest.raises(AcceptanceError):
        sign(value, settings())


@pytest.mark.parametrize(
    "changed",
    [
        {"tenant_id": "tenant-b"},
        {"source_id": "other"},
        {"pilot_id": "another-pilot"},
    ],
)
def test_signed_reference_cannot_cross_authenticated_scope_or_pilot(changed):
    token = sign(payload(**changed), settings())
    with pytest.raises(AcceptanceError) as error:
        verify(token, "search", claims(), settings(), now=NOW)
    assert error.value.status == 400
    assert error.value.error.code == "INVALID_MEASUREMENT_REFERENCE"


def test_reference_kind_prevents_using_a_search_authorization_as_exposure_proof():
    token = sign(payload(), settings())
    with pytest.raises(AcceptanceError):
        verify(token, "eligible", claims(), settings(), now=NOW)


def test_reference_expiry_and_future_issuance_are_enforced():
    token = sign(payload(), settings())
    with pytest.raises(AcceptanceError):
        verify(token, "search", claims(), settings(), now=NOW + 900)
    future = sign(payload(issued_at=NOW + 31, expires_at=NOW + 931), settings())
    with pytest.raises(AcceptanceError):
        verify(future, "search", claims(), settings(), now=NOW)


@pytest.mark.parametrize(
    "changed",
    [
        {"expires_at": NOW},
        {"expires_at": NOW + 901},
        {"retention_expires_at": NOW + 899},
        {"retention_expires_at": NOW + 7 * 86400 + 1},
        {"generation_id": str(UUID(int=1))},
        {"items": [{"item_id": "one", "position": 1}]},
    ],
)
def test_signing_rejects_lifetime_and_search_shape_violations(changed):
    with pytest.raises(AcceptanceError):
        sign(payload(**changed), settings())


def test_rotation_keeps_old_references_until_the_old_key_is_removed():
    old_token = sign(payload(), settings())
    rotated = settings(
        measurement_signing_keys=SecretStr(json.dumps({"old": OLD_KEY, "new": NEW_KEY})),
        measurement_active_key_id="new",
    )
    assert verify(old_token, "search", claims(), rotated, now=NOW).kind == "search"
    new_token = sign(payload(), rotated)
    assert new_token.startswith("m1.new.")
    assert verify(new_token, "search", claims(), rotated, now=NOW).kind == "search"
    retired = settings(
        measurement_signing_keys=SecretStr(json.dumps({"new": NEW_KEY})),
        measurement_active_key_id="new",
    )
    with pytest.raises(AcceptanceError):
        verify(old_token, "search", claims(), retired, now=NOW)


def test_signature_covers_the_key_identifier_and_exact_payload():
    token = sign(payload(), settings())
    version, key, body, signature = token.split(".")
    for changed in (
        token + ".extra",
        ".".join(("m2", key, body, signature)),
        ".".join((version, "unknown", body, signature)),
        ".".join((version, key, body + "x", signature)),
        ".".join((version, key, body, signature[:-1])),
        ".".join((version, key, body + "=", signature)),
        "x" * 16385,
        "not-a-token",
    ):
        with pytest.raises(AcceptanceError) as error:
            verify(changed, "search", claims(), settings(), now=NOW)
        assert error.value.error.code == "INVALID_MEASUREMENT_REFERENCE"


def test_valid_signature_does_not_allow_ambiguous_or_extra_payload_claims():
    value = Reference.model_validate(payload()).model_dump(mode="json", exclude_none=True)
    for raw in (
        json.dumps(value, sort_keys=True).encode(),
        json.dumps(value | {"untrusted_extra": "ignored?"}).encode(),
        json.dumps(value).replace('"kind": "search"', '"kind":"search","kind":"search"').encode(),
    ):
        with pytest.raises(AcceptanceError):
            verify(forged_payload(raw), "search", claims(), settings(), now=NOW)


def test_byte_limit_covers_utf8_result_identifiers():
    items = [{"item_id": "محصول" * 24 + str(index), "position": index} for index in range(1, 101)]
    with pytest.raises(AcceptanceError) as error:
        sign(payload(kind="eligible", generation_id=str(uuid4()), items=items), settings())
    assert error.value.error.code == "MEASUREMENT_REFERENCE_LIMIT"


def test_request_digest_preserves_content_and_rejects_malformed_unicode():
    first = request_digest({"q": "shared", "size": 2})
    assert first == request_digest({"size": 2, "q": "shared"})
    assert first != request_digest({"q": "shared", "size": 3})
    registered = RegisterSearch.model_validate(
        {"search_id": str(uuid4()), "session_id": str(uuid4()), "search": {"q": "shared"}}
    )
    assert request_digest(registered.search) == request_digest({"q": "shared"})
    with pytest.raises(AcceptanceError) as error:
        request_digest({"q": "\ud800"})
    assert error.value.status == 400


def test_enabled_sources_are_explicit_and_opt_in():
    assert enabled_for(settings(), claims())
    assert not enabled_for(settings(measurement_enabled=False), claims())
    assert not enabled_for(settings(), claims(source_id="unlisted"))
    assert not enabled_for(settings(), claims(tenant_id="tenant-a/catalog"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"measurement_sources": []},
        {"measurement_sources": ["tenant-a/catalog/another"]},
        {"measurement_sources": ["tenant-a/catalog", "tenant-a/catalog"]},
        {"measurement_signing_keys": None},
        {"measurement_signing_keys": SecretStr(json.dumps({"old": "too-short"}))},
        {"measurement_active_key_id": "missing"},
    ],
)
def test_invalid_enabled_measurement_configuration_fails_at_startup(overrides):
    with pytest.raises(ValidationError):
        settings(**overrides)


def test_event_normalizes_offset_time_and_requires_purchase_business_identity():
    ordinary = Event.model_validate(event())
    assert ordinary.occurred_at.tzinfo == timezone.utc
    assert ordinary.occurred_at == datetime(2033, 5, 18, 3, 33, 20, tzinfo=timezone.utc)
    purchase = Event.model_validate(event(event_type="purchase", business_key=str(uuid4())))
    assert isinstance(purchase.business_key, UUID)


@pytest.mark.parametrize(
    "changed",
    [
        {"occurred_at": "2033-05-18T07:03:20"},
        {"position": 0},
        {"position": True},
        {"position": 101},
        {"event_type": "purchase"},
        {"business_key": str(UUID(int=1))},
        {"event_type": "purchase", "business_key": "order-line-with-personal-details"},
        {"customer_email": "person@example.test"},
        {"tenant_id": "tenant-b"},
        {"reference": "x" * 16385},
    ],
)
def test_event_input_rejects_ambiguous_unbounded_and_private_fields(changed):
    with pytest.raises(ValidationError):
        Event.model_validate(event(**changed))


def test_search_registration_rejects_extra_identity_and_unsupported_search_fields():
    registration = {
        "search_id": str(uuid4()),
        "session_id": str(uuid4()),
        "search": {"q": "shared"},
    }
    with pytest.raises(ValidationError):
        RegisterSearch.model_validate(registration | {"tenant_id": "tenant-b"})
    with pytest.raises(ValidationError):
        RegisterSearch.model_validate(registration | {"search": {"q": "shared", "unknown": True}})
