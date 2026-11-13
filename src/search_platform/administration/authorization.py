from fastapi import Request
from sqlalchemy.exc import DBAPIError

from search_platform.accounts.api import call
from search_platform.administration.security import authenticate
from search_platform.contracts.errors import AcceptanceError


def authorize(request: Request, permission: str) -> tuple[str, str]:
    a, h = authenticate(request)
    try:
        with request.app.state.engine.begin() as connection:
            call(connection, "admin_authorize(:a,:h,:permission)", a=a, h=h, permission=permission)
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "42501":
            raise
        raise AcceptanceError(
            403, "ADMIN_ACCESS_DENIED", "Your access level does not permit this operation."
        ) from exc
    return a, h
