"""Opaque server credentials with explicit, fail-closed HTTP capabilities."""

import re
import secrets
from uuid import uuid4

from search_platform.accounts.security import token_hash
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.hybrid_search import HYBRID_SEARCH_PATH

KEY_PATTERN = re.compile(r"jya_([a-f0-9]{32})_([A-Za-z0-9_-]{43})", re.ASCII)
SCOPES = frozenset({"search:read", "catalog:read", "catalog:write", "events:read", "events:write"})


def generate_key() -> tuple[str, str, str]:
    identifier = uuid4().hex
    credential = f"jya_{identifier}_{secrets.token_urlsafe(32)}"
    return identifier, credential, token_hash(credential)


def parse_key(credential: str) -> tuple[str, str]:
    match = KEY_PATTERN.fullmatch(credential)
    if match is None:
        raise AcceptanceError(401, "AUTHENTICATION_FAILED", "Valid bearer credentials required.")
    return match[1], token_hash(credential)


def required_scope(method: str, path: str) -> str | None:
    if method == "POST" and path in {
        "/v1/measurements/searches",
        "/v1/measurements/events",
    }:
        return "events:write"
    if method == "DELETE" and re.fullmatch(r"/v1/measurements/sessions/[^/]+", path):
        return "events:write"
    if method == "GET" and (
        path in {"/v1/measurements/report", "/v1/measurements/diagnostics"}
        or re.fullmatch(r"/v1/measurements/events/[^/]+", path)
    ):
        return "events:read"
    if (method, path) in {
        ("GET", "/v1/search"),
        ("POST", "/v1/search"),
        ("POST", "/v2/search"),
        ("POST", HYBRID_SEARCH_PATH),
        ("POST", "/v2/search/facets/more"),
        ("POST", "/v1/search/cursors/release"),
        ("POST", "/v2/search/contexts/release"),
        ("POST", "/v1/billing/quote"),
    }:
        return "search:read"
    if method == "GET" and (
        path in {"/v1/catalog/search-status", "/v1/canonical/owned-item-scope"}
        or re.fullmatch(r"/v1/canonical/entities/item/[^/]+", path)
        or re.fullmatch(r"/v1/canonical/scopes/[^/]+/checkpoint", path)
        or re.fullmatch(r"/v1/receipts/[^/]+", path)
        or re.fullmatch(r"/v1/canonical/bulk-operations/[^/]+(?:/outcomes)?", path)
        or re.fullmatch(
            r"/v1/catalog/(?:brand|model|taxonomy|category|group|offer|inventory)/[^/]+", path
        )
    ):
        return "catalog:read"
    if method == "POST" and (
        path
        in {
            "/v1/canonical/mutations",
            "/v1/catalog/mutations",
            "/v1/canonical/objects",
            "/v1/canonical/bulk-operations",
            "/v1/publications",
        }
        or re.fullmatch(
            r"/v1/canonical/bulk-operations/[^/]+/actions/(?:validate|commit|abort)", path
        )
    ):
        return "catalog:write"
    if method == "PUT" and re.fullmatch(
        r"/v1/canonical/bulk-operations/[^/]+/(?:chunks|records)/[0-9]+", path
    ):
        return "catalog:write"
    return None


def authorize_scope(scopes: list[str], method: str, path: str) -> None:
    needed = required_scope(method, path)
    if needed is None or needed not in scopes:
        raise AcceptanceError(
            403, "API_KEY_SCOPE_REQUIRED", "This API key cannot perform this operation."
        )
