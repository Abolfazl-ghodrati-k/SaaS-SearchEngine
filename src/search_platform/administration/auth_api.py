from typing import Any, NoReturn

from fastapi import APIRouter, Request

from search_platform.accounts.api import DUMMY_HASH, auth_rate, call
from search_platform.accounts.contracts import Login, RefreshInput
from search_platform.accounts.security import new_token, password_matches, token_hash
from search_platform.administration.security import authenticate, issue
from search_platform.contracts.errors import AcceptanceError

router = APIRouter(prefix="/v1/admin", tags=["Administration"])


def invalid() -> NoReturn:
    raise AcceptanceError(401, "ADMIN_AUTH_REQUIRED", "Administrator credentials required.")


@router.post("/auth/login")
def login(request: Request, body: Login) -> dict[str, Any]:
    auth_rate(request, "admin:" + body.email)
    refresh = new_token()
    with request.app.state.engine.begin() as connection:
        account = call(connection, "admin_by_email(:e)", e=body.email)
        matched = password_matches(
            body.password,
            account["password_hash"] if account and account["password_hash"] else DUMMY_HASH,
        )
        if not account or not matched:
            invalid()
        account = call(
            connection,
            "admin_login(:e,:observed,:h)",
            e=body.email,
            observed=account["password_hash"],
            h=token_hash(refresh),
        )
        if not account:
            invalid()
    return issue(request, account, refresh, token_hash(refresh))


@router.post("/auth/refresh")
def refresh(request: Request, body: RefreshInput) -> dict[str, Any]:
    auth_rate(request)
    token = new_token()
    with request.app.state.engine.begin() as connection:
        account = call(
            connection,
            "admin_rotate(:old,:new)",
            old=token_hash(body.refresh_token),
            new=token_hash(token),
        )
    if not account:
        invalid()
    return issue(request, account, token, token_hash(token))


@router.get("/auth/me")
def me(request: Request) -> dict[str, Any]:
    a, h = authenticate(request)
    with request.app.state.engine.begin() as connection:
        account = call(connection, "admin_read(:a,:h,'me','{}'::jsonb)", a=a, h=h)
    return dict(
        account_id=account["admin_id"],
        tenant_id="administration",
        source_id="control",
        email=account["email"],
        display_name=account["display_name"],
        role="administrator",
        access_level=account["access_level"],
    )


@router.post("/auth/logout")
def logout(request: Request) -> dict[str, Any]:
    a, h = authenticate(request)
    with request.app.state.engine.begin() as connection:
        call(connection, "admin_write(:a,:h,'logout','{}'::jsonb)", a=a, h=h)
    return dict(status="signed_out")
