"""Routing enablement requires explicit measurement and assignment credentials."""

import json

import pytest
from pydantic import SecretStr, ValidationError

from search_platform.configuration.settings import Settings


def settings(**overrides):
    values = {
        "database_url": "postgresql+psycopg://unused",
        "auth_signing_key": "test-auth-signing-key-with-at-least-32-characters",
    }
    return Settings(**(values | overrides))


def measurement():
    return {
        "measurement_enabled": True,
        "measurement_sources": ["tenant/source"],
        "measurement_signing_keys": SecretStr(json.dumps({"v1": "m" * 32})),
    }


def test_routing_defaults_off_without_an_assignment_key():
    value = settings()
    assert value.routing_enabled is False and value.routing_assignment_key is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"routing_enabled": True},
        {"routing_enabled": True, "routing_assignment_key": SecretStr("r" * 32)},
        {"routing_enabled": True, **measurement()},
        {"routing_enabled": True, "routing_assignment_key": SecretStr("short"), **measurement()},
    ],
)
def test_routing_rejects_missing_prerequisites(overrides):
    with pytest.raises(ValidationError):
        settings(**overrides)


def test_explicit_routing_configuration_hides_the_assignment_secret():
    key = "routing-test-secret-with-at-least-32-characters"
    value = settings(routing_enabled=True, routing_assignment_key=SecretStr(key), **measurement())
    assert value.routing_enabled is True
    assert value.routing_assignment_key.get_secret_value() == key
    assert key not in value.model_dump_json() and key not in repr(value)
