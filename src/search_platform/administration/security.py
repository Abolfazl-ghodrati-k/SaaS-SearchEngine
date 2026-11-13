from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import jwt
from fastapi import Request
from sqlalchemy.exc import DBAPIError

from search_platform.accounts.api import call
from search_platform.contracts.errors import AcceptanceError


def issue(
    request: Request, account: dict[str, Any], refresh: str, session_hash: str
) -> dict[str, Any]:
    settings = request.app.state.settings
    now = int(datetime.now(timezone.utc).timestamp())
    token = jwt.encode(
        dict(
            sub=str(account["admin_id"]),
            role="administrator",
            access_level=account["access_level"],
            sid=session_hash,
            iat=now,
            nbf=now,
            exp=now + 900,
            iss=settings.auth_issuer,
            aud=settings.auth_audience + ":admin",
        ),
        settings.auth_signing_key.get_secret_value(),
        algorithm="HS256",
    )
    return dict(
        access_token=token,
        refresh_token=refresh,
        expires_in=900,
        token_type="bearer",
        account=dict(
            account_id=account["admin_id"],
            tenant_id="administration",
            source_id="control",
            email=account["email"],
            display_name=account["display_name"],
            role="administrator",
            access_level=account["access_level"],
        ),
    )


def authenticate(request: Request) -> tuple[str, str]:
    settings = request.app.state.settings
    try:
        header = request.headers.get("authorization", "")
        scheme, token = header.split(" ", 1)
        if scheme.lower() != "bearer" or len(token) > 4096:
            raise ValueError()
        data = jwt.decode(
            token,
            settings.auth_signing_key.get_secret_value(),
            algorithms=["HS256"],
            issuer=settings.auth_issuer,
            audience=settings.auth_audience + ":admin",
            options={"require": ["sub", "sid", "role", "exp", "iat", "nbf"]},
        )
        if data["role"] != "administrator" or data["exp"] - data["iat"] > 900:
            raise ValueError()
        UUID(data["sub"])
        with request.app.state.engine.begin() as connection:
            valid = call(
                connection, "admin_read(:a,:h,'me','{}'::jsonb)", a=data["sub"], h=data["sid"]
            )
        if not valid:
            raise ValueError()
        return data["sub"], data["sid"]
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "42501":
            raise
        raise AcceptanceError(
            401, "ADMIN_AUTH_REQUIRED", "Administrator credentials required."
        ) from exc
    except (ValueError, TypeError, KeyError, jwt.InvalidTokenError) as exc:
        raise AcceptanceError(
            401, "ADMIN_AUTH_REQUIRED", "Administrator credentials required."
        ) from exc
