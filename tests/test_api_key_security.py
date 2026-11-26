"""Dependency-free checks for secret format, capability fences and request resolution."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from pydantic import ValidationError

from search_platform.accounts.api_key_security import authorize_scope, generate_key, parse_key
from search_platform.accounts.api_keys import CreateKey
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.local_provision import issue_token
from search_platform.tenancy.request_authentication import authenticate_request


def test_generated_keys_are_independent_and_never_stored_as_plaintext():
    identifier, secret, digest = generate_key()
    assert parse_key(secret) == (identifier, digest)
    assert len(digest) == 64 and secret not in digest
    assert generate_key()[1] != secret
    for bad in [secret + "x", secret[:-1], "jya_bad", secret.upper(), secret + "\n"]:
        with pytest.raises(AcceptanceError) as error:
            parse_key(bad)
        assert error.value.status == 401


@pytest.mark.parametrize(
    "path",
    [
        "/v1/api-keys",
        "/v1/api-keys/123/revoke",
        "/v1/auth/me",
        "/v1/auth/logout",
        "/v1/wallet",
        "/v1/contracts",
        "/v1/admin/summary",
        "/v1/payments",
        "/v1/indexing/generations",
        "/v1/lexical-registries/example/revisions",
    ],
)
def test_even_all_key_scopes_cannot_access_account_or_control_operations(path):
    for method in ("GET", "POST", "PUT", "DELETE"):
        with pytest.raises(AcceptanceError) as error:
            authorize_scope(["search:read", "catalog:read", "catalog:write"], method, path)
        assert error.value.status == 403


@pytest.mark.parametrize(
    "method,path,scope",
    [
        ("GET", "/v1/search", "search:read"),
        ("POST", "/v1/search", "search:read"),
        ("POST", "/v2/search/facets/more", "search:read"),
        ("POST", "/v2/search/contexts/release", "search:read"),
        ("POST", "/v1/billing/quote", "search:read"),
        ("GET", "/v1/catalog/search-status", "catalog:read"),
        ("GET", "/v1/canonical/entities/item/product", "catalog:read"),
        ("GET", "/v1/canonical/bulk-operations/import/outcomes", "catalog:read"),
        ("POST", "/v1/canonical/mutations", "catalog:write"),
        ("POST", "/v1/canonical/bulk-operations/import/actions/validate", "catalog:write"),
        ("PUT", "/v1/canonical/bulk-operations/import/records/0", "catalog:write"),
        ("POST", "/v1/publications", "catalog:write"),
    ],
)
def test_permissions_are_explicit_and_independent(method, path, scope):
    authorize_scope([scope], method, path)
    with pytest.raises(AcceptanceError):
        authorize_scope([], method, path)


@pytest.mark.parametrize(
    "body",
    [
        {"name": " "},
        {"name": "bad\nname"},
        {"name": "x", "scopes": []},
        {"name": "x", "scopes": ["admin"]},
        {"name": "x", "expires_in_days": 0},
        {"name": "x", "expires_in_days": 366},
        {"name": "x", "expires_in_days": True},
        {"name": "x", "tenant_id": "other"},
    ],
)
def test_key_inputs_cannot_change_tenant_or_escape_lifetime_and_scope_bounds(body):
    with pytest.raises(ValidationError):
        CreateKey.model_validate(body)


class Lookup:
    def __init__(self, value):
        self.value = value
        self.calls = 0

    @contextmanager
    def begin(self):
        yield self

    connect = begin

    def execute(self, statement, parameters):
        self.calls += 1
        return SimpleNamespace(scalar_one=lambda: self.value)


def request_for(app, credential, path="/v1/search"):
    return Request(
        {
            "type": "http",
            "app": app,
            "state": {},
            "method": "POST",
            "path": path,
            "headers": [(b"authorization", f"Bearer {credential}".encode())],
        }
    )


def test_key_is_checked_once_per_request_and_revocation_is_seen_by_next_request():
    app = FastAPI()
    app.state.engine = Lookup(
        {
            "tenant_id": "tenant",
            "source_id": "source",
            "principal_id": "owner",
            "credential_version": 1,
            "scopes": ["search:read"],
        }
    )
    secret = generate_key()[1]
    request = request_for(app, secret)
    claims = authenticate_request(request)
    assert claims.tenant_id == "tenant" and claims.sub == "owner"
    assert authenticate_request(request) is claims and app.state.engine.calls == 1
    app.state.engine.value = None
    with pytest.raises(AcceptanceError) as error:
        authenticate_request(request_for(app, secret))
    assert error.value.status == 401


def test_key_cannot_be_reused_as_an_owner_credential():
    app = FastAPI()
    app.state.engine = Lookup(
        {
            "tenant_id": "tenant",
            "source_id": "source",
            "principal_id": "owner",
            "credential_version": 1,
            "scopes": ["search:read", "catalog:read", "catalog:write"],
        }
    )
    with pytest.raises(AcceptanceError) as error:
        authenticate_request(request_for(app, generate_key()[1], "/v1/api-keys"))
    assert error.value.status == 403


def test_existing_jwt_authentication_does_not_add_a_key_lookup():
    app = FastAPI()
    app.state.settings = Settings(
        database_url="postgresql+psycopg://unused:unused@127.0.0.1/unused",
        auth_signing_key="unit-test-signing-key-with-at-least-32-characters",
    )
    token = issue_token(app.state.settings, "tenant", "source", "owner", 1)
    assert authenticate_request(request_for(app, token)).tenant_id == "tenant"
