from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy.exc import DBAPIError

from search_platform.accounts.api import call
from search_platform.accounts.security import new_token, token_hash
from search_platform.administration.invitation_contracts import (
    ChangeAdminAccess,
    InviteAdmin,
)
from search_platform.administration.invitation_delivery import deliver, setup_url
from search_platform.administration.security import authenticate
from search_platform.contracts.errors import AcceptanceError

router = APIRouter(prefix="/v1/admin", tags=["Administrator access"])


def operation(request: Request, expression: str, **params: Any) -> Any:
    a, h = authenticate(request)
    try:
        with request.app.state.engine.begin() as connection:
            result = call(connection, expression, a=a, h=h, **params)
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "42501":
            raise
        raise AcceptanceError(
            403, "ADMIN_ACCESS_DENIED", "Main administrator access required."
        ) from exc
    if isinstance(result, dict) and result.get("error"):
        raise AcceptanceError(
            409, result["error"], "Administrator operation could not be completed."
        )
    return result


@router.get("/administrators")
def administrators(request: Request) -> Any:
    return operation(request, "admin_list_administrators(:a,:h)")


@router.post("/administrators/invitations", status_code=201)
def invite(request: Request, body: InviteAdmin) -> Any:
    authenticate(request)
    token = new_token()
    url = setup_url(request, token)
    result = operation(
        request,
        "admin_invite(:a,:h,:e,:n,:level,:invitation_hash)",
        e=body.email,
        n=body.display_name,
        level=body.access_level,
        invitation_hash=token_hash(token),
    )
    return dict(**result, **deliver(request, body.email, url))


@router.post("/administrators/access")
def change_access(request: Request, body: ChangeAdminAccess) -> Any:
    return operation(
        request,
        "admin_change_access(:a,:h,:target,:level,:enabled)",
        target=body.admin_id,
        level=body.access_level,
        enabled=body.active,
    )
