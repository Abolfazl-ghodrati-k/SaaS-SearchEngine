"""Reserve, settle and replay billed search at the shared HTTP route boundary."""

import json
import logging
import re
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy import Connection, text
from starlette.concurrency import run_in_threadpool

from search_platform.accounts.api import call, financial_result
from search_platform.accounts.pricing import AGREEMENT_VERSION, DEFAULT_SIZE, quote
from search_platform.accounts.security import token_hash
from search_platform.contracts.contextual_facets import ContextualCursor, ContextualFirst
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.hybrid_search import HYBRID_SEARCH_ROUTE, HybridSearchRequest
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.performance import dispatched, measured_connect
from search_platform.tenancy.authentication import Claims, authenticated_transaction
from search_platform.tenancy.request_authentication import authenticate_request

BillingKey = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        description="Required for prepaid customer searches. Reuse only for an identical retry.",
    ),
]

logger = logging.getLogger(__name__)
BILLED_ROUTES = {
    "GET /v1/search",
    "POST /v1/search",
    "POST /v2/search",
    "POST /v2/search/facets/more",
    HYBRID_SEARCH_ROUTE,
}


def request_quote(
    connection: Connection, claims: Claims, route: str, payload: dict[str, Any]
) -> dict[str, Any]:
    try:
        if route == "GET /v1/search":
            if set(payload) != {"q"}:
                raise AcceptanceError(
                    400, "INVALID_SEARCH_QUERY", "Only one q parameter is supported."
                )
            value: Any = ProfileSearchRequest.model_validate(payload)
            return quote(value.q, 20, 0, 0)
        if route == "POST /v1/search":
            value = ProfileSearchRequest.model_validate(payload)
        elif route == HYBRID_SEARCH_ROUTE:
            hybrid = HybridSearchRequest.model_validate(payload)
            return quote(hybrid.q, hybrid.size or DEFAULT_SIZE, len(hybrid.filters), 0)
        elif route == "POST /v2/search/facets/more" or "cursor" in payload:
            value = ContextualCursor.model_validate(payload)
        else:
            value = ContextualFirst.model_validate(payload)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc
    cursor = getattr(value, "cursor", None)
    if cursor:
        saved = connection.execute(
            text("""SELECT quote FROM platform.billing_cursor
          WHERE tenant_id=:t AND source_id=:s AND token_hash=:h AND expires_at>clock_timestamp()"""),
            {"t": claims.tenant_id, "s": claims.source_id, "h": token_hash(cursor)},
        ).scalar_one_or_none()
        if saved is None:
            raise AcceptanceError(
                400,
                "INVALID_BILLING_CURSOR",
                "Cursor has no live billing context for this account.",
            )
        return dict(saved)
    facets = (
        len(value.facets)
        if isinstance(value, ProfileSearchRequest)
        else len(value.facet_groups or [])
    )
    return quote(value.q, value.size or DEFAULT_SIZE, len(value.filters), facets)


def _prepare(
    request: Request, claims: Claims, route: str, payload: dict[str, Any], key: str | None
) -> dict[str, Any] | None:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        account = connection.execute(
            text(
                "SELECT account_id FROM platform.customer_account WHERE tenant_id=:t AND principal_id=:p AND source_id=:s"
            ),
            {"t": claims.tenant_id, "p": claims.sub, "s": claims.source_id},
        ).scalar_one_or_none()
        # Operator-provisioned workload credentials keep their existing contract.
        # Public signup always creates a billed customer account and cannot select a tenant.
        if account is None:
            if call(connection, "customer_billed_tenant()"):
                raise AcceptanceError(
                    403,
                    "CUSTOMER_OWNER_REQUIRED",
                    "Use the customer owner credential for billed searches.",
                )
            return None
        if key is None or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
            raise AcceptanceError(
                400,
                "IDEMPOTENCY_KEY_REQUIRED",
                "Send an Idempotency-Key header of 8–128 letters, digits, dots, colons, underscores or hyphens.",
            )
        try:
            fingerprint = token_hash(
                json.dumps(
                    {
                        "route": route,
                        "query": list(request.query_params.multi_items()),
                        "body": payload,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
        except UnicodeError as exc:
            # JSON escapes can decode to lone surrogates before schema validation.
            # Reject these before hashing can fail or a charge can be reserved.
            raise AcceptanceError(
                400, "INVALID_REQUEST", "Search requests must contain valid Unicode."
            ) from exc
        saved = connection.execute(
            text(
                "SELECT quote FROM platform.billed_search WHERE tenant_id=:t AND source_id=:s AND idempotency_key=:k"
            ),
            {"t": claims.tenant_id, "s": claims.source_id, "k": key},
        ).scalar_one_or_none()
        pricing = saved or request_quote(connection, claims, route, payload)
        result = call(
            connection,
            "customer_reserve_search(:key,:hash,CAST(:quote AS jsonb),:agreement)",
            key=key,
            hash=fingerprint,
            quote=json.dumps(pricing),
            agreement=AGREEMENT_VERSION,
        )
    # Raise after committing recovery of expired reservations.
    return financial_result(result)


def _cursor_quotes(payload: Any, pricing: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key in ("next_cursor", "more_cursor") and isinstance(value, str):
                found.append(
                    {
                        "hash": token_hash(value),
                        "quote": quote("", 50, 0, 1) if key == "more_cursor" else pricing,
                    }
                )
            else:
                found.extend(_cursor_quotes(value, pricing))
    elif isinstance(payload, list):
        for value in payload:
            found.extend(_cursor_quotes(value, pricing))
    return found


def _settle(
    request: Request, claims: Claims, reservation: dict[str, Any], response: Response | None
) -> bool:
    ok = response is not None and 200 <= response.status_code < 300
    body = bytes(response.body).decode("utf-8") if ok and response is not None else None
    cursors = _cursor_quotes(json.loads(body), reservation["quote"]) if body else []
    with measured_connect(request.app.state.engine) as connection:
        with connection.begin():
            # Finalize an existing reservation even if logout/revocation raced execution.
            connection.execute(
                text(
                    "SELECT set_config('app.tenant_id',:t,true),set_config('app.source_id',:s,true),set_config('app.principal_id',:p,true)"
                ),
                {"t": claims.tenant_id, "s": claims.source_id, "p": claims.sub},
            )
            result = call(
                connection,
                "customer_settle_search(CAST(:id AS uuid),:ok,:body,:status,:mime,CAST(:cursors AS jsonb))",
                id=reservation["operation_id"],
                ok=ok,
                body=body,
                status=response.status_code if response else None,
                mime=response.headers.get("content-type") if response else None,
                cursors=json.dumps(cursors),
            )
        outcome = result["outcome"] if isinstance(result, dict) else None
        if outcome == "succeeded":
            return True
        if outcome == "refunded" or (outcome == "unchanged" and result.get("state") == "refunded"):
            request.state.billing_refund_confirmed = True
            return False
        refunded = False
        if outcome == "expired":
            try:
                with connection.begin():
                    connection.execute(
                        text(
                            "SELECT set_config('app.tenant_id',:t,true),set_config('app.source_id',:s,true),set_config('app.principal_id',:p,true)"
                        ),
                        {"t": claims.tenant_id, "s": claims.source_id, "p": claims.sub},
                    )
                    refund_result = call(
                        connection,
                        "customer_settle_search(CAST(:id AS uuid),:ok,NULL,NULL,NULL,CAST('[]' AS jsonb))",
                        id=reservation["operation_id"],
                        ok=False,
                    )
                refund_outcome = (
                    refund_result["outcome"] if isinstance(refund_result, dict) else None
                )
                refunded = refund_outcome == "refunded" or (
                    refund_outcome == "unchanged" and refund_result.get("state") == "refunded"
                )
            except Exception:
                logger.warning(
                    "search_billing_refund_deferred operation=%s", reservation["operation_id"]
                )
        request.state.billing_refund_confirmed = refunded
        return False


def _billing_headers(response: Response, reservation: dict[str, Any], replay: bool) -> Response:
    response.headers["X-Search-Cost-Rial"] = str(reservation["price"])
    response.headers["X-Billing-Operation-Id"] = str(reservation["operation_id"])
    response.headers["X-Idempotent-Replay"] = str(replay).lower()
    response.headers["Cache-Control"] = "no-store"
    return response


class BilledSearchRoute(APIRoute):
    def get_route_handler(self) -> Callable[..., Any]:
        original = super().get_route_handler()

        async def billed(request: Request) -> Response:
            route = request.method + " " + request.url.path
            if route not in BILLED_ROUTES:
                return await original(request)
            if route == HYBRID_SEARCH_ROUTE:
                if getattr(request.app.state, "hybrid_search", None) is None:
                    raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Resource not found.")
                if request.query_params:
                    raise AcceptanceError(
                        400, "INVALID_SEARCH_REQUEST", "Search parameters belong in the body."
                    )
            claims = await dispatched("billing_authentication", authenticate_request, request)
            if request.method == "GET":
                payload = dict(request.query_params)
            else:
                try:
                    payload = await request.json()
                except (ValueError, UnicodeDecodeError) as exc:
                    raise AcceptanceError(
                        400, "INVALID_REQUEST", "A JSON request body is required."
                    ) from exc
                if not isinstance(payload, dict):
                    raise AcceptanceError(400, "INVALID_REQUEST", "A JSON object is required.")
            reservation = await dispatched(
                "billing_prepare",
                _prepare,
                request,
                claims,
                route,
                payload,
                request.headers.get("idempotency-key"),
            )
            if reservation is None:
                return await original(request)
            request.state.billing_managed = True
            request.state.billing_quote = reservation["quote"]
            if reservation["state"] == "succeeded":
                return _billing_headers(
                    Response(
                        content=reservation["response_body"],
                        status_code=reservation["response_status"],
                        headers={"content-type": reservation["response_type"]},
                    ),
                    reservation,
                    True,
                )
            try:
                response = await original(request)
            except Exception:
                try:
                    await dispatched("billing_settle", _settle, request, claims, reservation, None)
                except Exception:
                    logger.warning(
                        "search_billing_refund_deferred operation=%s", reservation["operation_id"]
                    )
                raise
            committed = await dispatched(
                "billing_settle", _settle, request, claims, reservation, response
            )
            if 200 <= response.status_code < 300 and not committed:
                if route == "POST /v2/search" and "cursor" not in payload:
                    from search_platform.search.contextual import discard_undelivered_context

                    context = json.loads(bytes(response.body)).get("context")
                    if context is not None:
                        state = request.app.state
                        await run_in_threadpool(
                            discard_undelivered_context,
                            state.engine,
                            state.search_engine,
                            state.settings,
                            claims,
                            context["token"],
                        )
                message = (
                    "Search reservation expired and was refunded. Use a new idempotency key."
                    if getattr(request.state, "billing_refund_confirmed", True)
                    else "Search reservation expired; refund is pending recovery. Use a new idempotency key."
                )
                raise AcceptanceError(503, "SEARCH_BILLING_EXPIRED", message)
            return _billing_headers(response, reservation, False)

        return billed
