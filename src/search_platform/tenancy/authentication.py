"""Local trusted-issuer bearer verification; no tenant selection from HTTP payloads."""

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from time import perf_counter
from typing import Annotated, ContextManager

import jwt
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Connection, Engine, text

from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import OpaqueId
from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.performance import measured_connect, record, timed
from search_platform.tenancy.context import TenantContext


class Claims(BaseModel):
    sub: OpaqueId
    tenant_id: OpaqueId
    source_id: OpaqueId
    credential_version: Annotated[int, Field(strict=True, ge=1)]
    exp: Annotated[int, Field(strict=True)]
    iat: Annotated[int, Field(strict=True)]
    nbf: Annotated[int, Field(strict=True)]


@timed("jwt")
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
def _connection_transaction(connection: Connection) -> Iterator[Connection]:
    with connection.begin():
        yield connection


@contextmanager
def _engine_transaction(engine: Engine) -> Iterator[Connection]:
    with measured_connect(engine) as connection, connection.begin():
        yield connection


@contextmanager
def authenticated_transaction(
    engine: Engine | Connection, claims: Claims, *, compact: bool = False
) -> Iterator[tuple[Connection, TenantContext]]:
    context = TenantContext(tenant_id=claims.tenant_id, source_id=claims.source_id)
    transaction: ContextManager[Connection]
    if isinstance(engine, Connection):
        if not engine.in_transaction():
            if not compact:
                raise ValueError("Shared canonical connection needs an active transaction")
            transaction = _connection_transaction(engine)
        else:
            transaction = nullcontext(engine)
    else:
        transaction = _engine_transaction(engine)
    started = perf_counter()
    finish_started = None
    try:
        with transaction as connection:
            record("pool_checkout" if isinstance(engine, Engine) else "transaction_begin", started)
            parameters = {
                "tenant": context.tenant_id,
                "source": context.source_id,
                "principal": claims.sub,
                "credential": claims.credential_version,
            }
            if compact:
                valid = connection.execute(
                    text(
                        "SELECT platform.authenticate_source_context(:tenant,:source,:principal,:credential)"
                    ),
                    parameters,
                ).scalar_one()
            else:
                connection.execute(
                    text(
                        "SELECT set_config('app.tenant_id', :tenant, true), "
                        "set_config('app.source_id', :source, true), "
                        "set_config('app.principal_id', :principal, true), "
                        "set_config('app.credential_version', CAST(:credential AS text), true)"
                    ),
                    parameters,
                )
                source = (
                    connection.execute(
                        text(
                            "SELECT principal_id,active,credential_version FROM platform.source_registration "
                            "WHERE tenant_id=:tenant AND source_id=:source"
                        ),
                        parameters,
                    )
                    .mappings()
                    .one_or_none()
                )
                valid = (
                    source is not None
                    and source["active"]
                    and source["principal_id"] == claims.sub
                    and source["credential_version"] == claims.credential_version
                )
            if not valid:
                raise AcceptanceError(
                    401, "AUTHENTICATION_FAILED", "Valid bearer credentials required."
                )
            transaction_started = perf_counter()
            try:
                yield connection, context
            finally:
                record("transaction_body", transaction_started)
                finish_started = perf_counter()
    finally:
        if finish_started is not None:
            # Includes transaction completion and pool return, which cursor SQL
            # hooks cannot observe. Never reports this wait as query execution.
            record("transaction_finish", finish_started)
