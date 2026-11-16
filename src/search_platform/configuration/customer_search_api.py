"""Customer-owned rollout and active search metadata API."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text

from search_platform.accounts.api import require_account
from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.configuration import contextual_facets_store, customer_rollouts
from search_platform.configuration.lexical_registry_store import reconstruct_normalized
from search_platform.tenancy.authentication import Claims, authenticated_transaction

router = APIRouter()
Authenticated = Annotated[Claims, Depends(authenticate)]


@router.post("/v1/search-configuration/rollouts", status_code=202, responses=errors)
def deploy(
    body: customer_rollouts.RolloutRequest, request: Request, claims: Authenticated
) -> dict[str, Any]:
    return customer_rollouts.request(request.app.state.engine, claims, body)


@router.get("/v1/search-configuration/rollouts/latest", responses=errors)
def deployment(request: Request, claims: Authenticated) -> dict[str, Any]:
    return customer_rollouts.latest(request.app.state.engine, claims)


@router.get("/v1/search-configuration", responses=errors)
def configuration(request: Request, claims: Authenticated) -> dict[str, Any]:
    engine = request.app.state.engine
    with authenticated_transaction(engine, claims) as (connection, context):
        require_account(connection, claims)
        active = (
            connection.execute(
                text("""SELECT g.generation_id,g.compilation_id,r.* FROM platform.search_generation g
              JOIN platform.lexical_registry_revision r ON r.tenant_id=g.tenant_id
              AND r.registry_id=g.registry_id AND r.revision=g.target_registry_revision
              WHERE g.tenant_id=:tenant AND g.state='active'"""),
                {"tenant": context.tenant_id},
            )
            .mappings()
            .one_or_none()
        )
        value = (
            None
            if active is None
            else {
                "generation_id": active["generation_id"],
                "compilation_id": active["compilation_id"],
                "configuration": reconstruct_normalized(active).model_dump(mode="json"),
            }
        )
    if value is not None:
        policy = contextual_facets_store.read(engine, claims, value["compilation_id"])
        value["facets"] = policy.bundle["normalized"]
    return {"active": value}
