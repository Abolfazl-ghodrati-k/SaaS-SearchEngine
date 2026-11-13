import json
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Query, Request
from sqlalchemy.exc import DBAPIError, IntegrityError

from search_platform.accounts.api import call
from search_platform.accounts.security import password_hash
from search_platform.administration.authorization import authorize
from search_platform.administration.contracts import AdjustWallet, CreateUser, EditUser
from search_platform.administration.security import authenticate
from search_platform.contracts.errors import AcceptanceError

router = APIRouter(prefix="/v1/admin", tags=["Administration"])


def execute(request: Request, action: str, payload: dict[str, Any], write: bool = False) -> Any:
    a, h = authenticate(request)
    try:
        with request.app.state.engine.begin() as connection:
            result = call(
                connection,
                f"admin_{'write' if write else 'read'}(:a,:h,:action,CAST(:p AS jsonb))",
                a=a,
                h=h,
                action=action,
                p=json.dumps(payload, default=str),
            )
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        raise AcceptanceError(409, "ACCOUNT_EXISTS", "This email is already assigned.") from exc
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "42501":
            raise
        raise AcceptanceError(
            403, "ADMIN_ACCESS_DENIED", "Your access level does not permit this operation."
        ) from exc
    if result and "error" in result:
        raise AcceptanceError(
            404 if result["error"] == "RESOURCE_NOT_FOUND" else 409,
            result["error"],
            "Administrator operation could not be completed.",
        )
    return result


@router.get("/{collection}")
def listing(
    request: Request,
    collection: Literal["users", "jobs", "usage", "summary", "audit"],
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
    q: Annotated[str, Query(max_length=128)] = "",
    tenant_id: Annotated[str, Query(max_length=128)] = "",
    status: Annotated[str, Query(max_length=32)] = "",
    kind: Annotated[str, Query(max_length=32)] = "",
) -> Any:
    result = execute(
        request,
        collection,
        dict(page=page, page_size=page_size, q=q, tenant_id=tenant_id, status=status, kind=kind),
    )
    return {**result, "page": page, "page_size": page_size} if collection != "summary" else result


@router.post("/users", status_code=201)
def create_user(request: Request, body: CreateUser) -> Any:
    authorize(request, "users_write")
    return execute(
        request,
        "create_user",
        dict(
            email=body.email,
            display_name=body.display_name,
            password_hash=password_hash(body.password),
            account_id=uuid4(),
            new_tenant="customer-" + uuid4().hex,
            principal_id=str(uuid4()),
        ),
        True,
    )


@router.post("/users/{tenant_id}")
def edit_user(request: Request, tenant_id: str, body: EditUser) -> Any:
    return execute(request, "edit_user", dict(tenant_id=tenant_id, **body.model_dump()), True)


@router.post("/users/{tenant_id}/wallet-adjustments")
def adjust_wallet(request: Request, tenant_id: str, body: AdjustWallet) -> Any:
    if body.amount_rial == 0:
        raise AcceptanceError(400, "INVALID_AMOUNT", "Adjustment cannot be zero.")
    return execute(request, "adjust_wallet", dict(tenant_id=tenant_id, **body.model_dump()), True)
