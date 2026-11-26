"""Resolve account JWTs or opaque API keys once at the HTTP request boundary."""

from time import time
from uuid import UUID

from fastapi import Request
from sqlalchemy import text

from search_platform.accounts.api_key_security import authorize_scope, parse_key
from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.performance import measured_connect
from search_platform.tenancy.authentication import Claims, verify_bearer


def authenticate_request(request: Request) -> Claims:
    cached = getattr(request.state, "verified_request_claims", None)
    if isinstance(cached, Claims):
        return cached
    authorization = request.headers.get("authorization")
    parts = authorization.split(" ", 1) if authorization else []
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].startswith("jya_"):
        identifier, digest = parse_key(parts[1])
        with measured_connect(request.app.state.engine) as connection, connection.begin():
            value = connection.execute(
                text("SELECT platform.api_key_authenticate(CAST(:id AS uuid),:digest)"),
                {"id": str(UUID(hex=identifier)), "digest": digest},
            ).scalar_one()
        if value is None:
            raise AcceptanceError(
                401, "AUTHENTICATION_FAILED", "Valid bearer credentials required."
            )
        authorize_scope(value["scopes"], request.method, request.url.path)
        now = int(time())
        claims = Claims(
            sub=value["principal_id"],
            tenant_id=value["tenant_id"],
            source_id=value["source_id"],
            credential_version=value["credential_version"],
            iat=now,
            nbf=now,
            exp=now + 900,
        )
        request.state.api_key_id = identifier
    else:
        claims = verify_bearer(authorization, request.app.state.settings)
    request.state.claims = claims
    request.state.verified_request_claims = claims
    return claims
