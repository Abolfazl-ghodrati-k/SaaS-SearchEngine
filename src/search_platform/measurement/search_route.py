"""Optional signed measurement metadata around the existing paid search route."""

import json
from collections.abc import Callable, Coroutine
from datetime import datetime, timezone
from typing import Any, cast

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from search_platform.accounts.search_billing import BilledSearchRoute
from search_platform.contracts.contextual_facets import ContextualCursor, ContextualFirst
from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.performance import dispatched
from search_platform.measurement.references import enabled_for, request_digest, sign, verify
from search_platform.tenancy.request_authentication import authenticate_request

SEARCH_BODY: TypeAdapter[ContextualFirst | ContextualCursor] = TypeAdapter(
    ContextualFirst | ContextualCursor
)


class MeasurementSearchRoute(BilledSearchRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = cast(
            Callable[[Request], Coroutine[Any, Any, Response]], super().get_route_handler()
        )

        async def measured(request: Request) -> Response:
            supplied = request.headers.get("X-Search-Measurement")
            settings = request.app.state.settings
            if request.url.path != "/v2/search" or not supplied or not settings.measurement_enabled:
                return await original(request)
            claims = await dispatched("measurement_authentication", authenticate_request, request)
            if not enabled_for(settings, claims):
                return await original(request)
            reference = verify(supplied, "search", claims, settings)
            try:
                body = SEARCH_BODY.validate_python(await request.json())
            except (ValidationError, ValueError):
                return await original(request)
            if request_digest(body) != reference.request_digest:
                raise AcceptanceError(
                    409,
                    "MEASUREMENT_REQUEST_CONFLICT",
                    "The reference belongs to a different search.",
                )
            receipt: dict[str, Any] = {"search_id": reference.search_id, "response_status": 500}
            try:
                response = await original(request)
            except AcceptanceError as error:
                receipt["response_status"] = error.status
                request.app.state.measurement_receipts.submit(claims, **receipt)
                raise
            except RequestValidationError:
                receipt["response_status"] = 400
                request.app.state.measurement_receipts.submit(claims, **receipt)
                raise
            except SQLAlchemyError:
                receipt["response_status"] = 503
                request.app.state.measurement_receipts.submit(claims, **receipt)
                raise
            except Exception:
                request.app.state.measurement_receipts.submit(claims, **receipt)
                raise
            receipt["response_status"] = response.status_code
            response.headers["Cache-Control"] = "no-store"
            if response.status_code == 200:
                try:
                    payload = json.loads(bytes(response.body))
                    items = [
                        {"item_id": item["item_id"], "position": position}
                        for position, item in enumerate(payload["items"], 1)
                    ]
                    eligible = reference.model_dump(mode="json")
                    eligible.update(
                        kind="eligible",
                        items=items,
                        generation_id=payload["generation_id"],
                        compiled_semantic_digest=payload["compiled_semantic_digest"],
                        policy_digest=payload["policy"]["digest"],
                        issued_at=int(datetime.now(timezone.utc).timestamp()),
                        expires_at=reference.retention_expires_at,
                    )
                    receipt.update(
                        result_count=len(items), result_digest=request_digest({"items": items})
                    )
                    response.headers["X-Search-Results-Reference"] = sign(eligible, settings)
                except (AcceptanceError, KeyError, TypeError, ValueError):
                    response.headers["X-Measurement-Status"] = "reference_unavailable"
            request.app.state.measurement_receipts.submit(claims, **receipt)
            return response

        return measured
