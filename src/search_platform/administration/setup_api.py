from typing import Any

from fastapi import APIRouter, Request

from search_platform.accounts.api import auth_rate, call
from search_platform.accounts.contracts import ResetPassword, TokenInput
from search_platform.accounts.security import password_hash, token_hash
from search_platform.contracts.errors import AcceptanceError

router = APIRouter(prefix="/v1/admin", tags=["Administrator password setup"])


@router.post("/auth/invitations/inspect")
def inspect(request: Request, body: TokenInput) -> Any:
    auth_rate(request)
    with request.app.state.engine.begin() as connection:
        result = call(connection, "admin_inspect_invitation(:h)", h=token_hash(body.token))
    if not result:
        raise AcceptanceError(
            400, "INVALID_INVITATION", "This invitation is invalid, expired or already used."
        )
    return result


@router.post("/auth/set-password")
def set_password(request: Request, body: ResetPassword) -> Any:
    auth_rate(request)
    with request.app.state.engine.begin() as connection:
        valid = call(connection, "admin_inspect_invitation(:h)", h=token_hash(body.token))
        if not valid:
            raise AcceptanceError(
                400, "INVALID_INVITATION", "This invitation is invalid, expired or already used."
            )
        result = call(
            connection,
            "admin_set_password(:h,:new_hash)",
            h=token_hash(body.token),
            new_hash=password_hash(body.password),
        )
    if not result:
        raise AcceptanceError(
            400, "INVALID_INVITATION", "This invitation is invalid, expired or already used."
        )
    return dict(status="password_set")
