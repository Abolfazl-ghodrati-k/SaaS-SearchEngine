"""Local trusted-issuer bearer verification; no tenant selection from HTTP payloads."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

import jwt
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Connection, Engine, text

from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.errors import AcceptanceError
from search_platform.tenancy.context import TenantContext


class Claims(BaseModel):
    sub: OpaqueId
    tenant_id: OpaqueId
    source_id: OpaqueId
    credential_version: Annotated[int, Field(strict=True, ge=1)]
    exp: Annotated[int, Field(strict=True)]
    iat: Annotated[int, Field(strict=True)]
    nbf: Annotated[int, Field(strict=True)]


def verify_bearer(authorization: str | None, settings: Settings) -> Claims:
    try:
        if authorization is None or len(authorization) > 4096:
            raise ValueError("Missing credential")
        scheme, token = authorization.split(" ", 1)
        if scheme.lower() != "bearer":
            raise ValueError("Invalid scheme")
        data = jwt.decode(
            token,
            settings.auth_signing_key.get_secret_value(),
            algorithms=["HS256"],
            issuer=settings.auth_issuer,
            audience=settings.auth_audience,
            options={
                "require": [
                    "exp",
                    "iat",
                    "nbf",
                    "sub",
                    "iss",
                    "aud",
                    "tenant_id",
                    "source_id",
                    "credential_version",
                ]
            },
        )
        claims = Claims.model_validate(data)
        if not 0 < claims.exp - claims.iat <= 900 or claims.nbf != claims.iat:
            raise ValueError("Invalid token lifetime")
        return claims
    except (TypeError, ValueError, jwt.InvalidTokenError, ValidationError) as exc:
        raise AcceptanceError(
            401, "AUTHENTICATION_FAILED", "Valid bearer credentials required."
        ) from exc


@contextmanager
def authenticated_transaction(
    engine: Engine, claims: Claims
) -> Iterator[tuple[Connection, TenantContext]]:
    context = TenantContext(tenant_id=claims.tenant_id, source_id=claims.source_id)
    with engine.begin() as connection:
        connection.execute(
            text(
                "SELECT set_config('app.tenant_id', :tenant, true), "
                "set_config('app.source_id', :source, true)"
            ),
            {"tenant": context.tenant_id, "source": context.source_id},
        )
        source = (
            connection.execute(
                text(
                    "SELECT principal_id, active, credential_version "
                    "FROM platform.source_registration WHERE tenant_id=:tenant "
                    "AND source_id=:source"
                ),
                {"tenant": context.tenant_id, "source": context.source_id},
            )
            .mappings()
            .one_or_none()
        )
        if (
            source is None
            or not source["active"]
            or source["principal_id"] != claims.sub
            or source["credential_version"] != claims.credential_version
        ):
            raise AcceptanceError(
                401, "AUTHENTICATION_FAILED", "Valid bearer credentials required."
            )
        yield connection, context
