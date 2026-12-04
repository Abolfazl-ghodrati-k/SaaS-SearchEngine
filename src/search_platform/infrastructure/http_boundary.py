"""Bound streamed request bodies before JSON parsing and attach safe correlation IDs."""

from uuid import uuid4

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from search_platform.contracts.acceptance import ErrorDetail, ErrorResponse

MAX_BODY_BYTES = 16384
MAX_SNAPSHOT_CHUNK_BYTES = 262144


class HttpBoundary:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id

        async def correlated_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                if scope["path"].startswith(
                    (
                        "/v1/auth/",
                        "/v1/contracts",
                        "/v1/payments",
                        "/v1/wallet",
                        "/v1/financial/",
                        "/v1/onboarding",
                        "/v1/api-keys",
                        "/v1/search-configuration",
                        "/v1/catalog-collections",
                        "/v1/measurements",
                    )
                ):
                    message["headers"] = [
                        (k, v)
                        for k, v in message.get("headers", [])
                        if k.lower() != b"cache-control"
                    ] + [(b"cache-control", b"no-store")]
                message = {
                    **message,
                    "headers": [
                        (key, value)
                        for key, value in message.get("headers", [])
                        if key.lower() != b"x-request-id"
                    ]
                    + [(b"x-request-id", request_id.encode("ascii"))],
                }
            await send(message)

        is_chunk = scope["path"].startswith("/v1/snapshots/") and "/chunks/" in scope["path"]
        is_bulk_records = (
            scope["path"].startswith("/v1/canonical/bulk-operations/")
            and "/records/" in scope["path"]
        )
        limit = (
            1048576 if is_bulk_records else MAX_SNAPSHOT_CHUNK_BYTES if is_chunk else MAX_BODY_BYTES
        )
        customer = scope["path"].startswith(
            (
                "/v1/auth/",
                "/v1/contracts",
                "/v1/payments",
                "/v1/billing/",
                "/v1/api-keys",
                "/v1/search-configuration",
                "/v1/measurements",
            )
        )
        bounded = (
            customer
            or scope["path"] in ("/v1/canonical/mutations", "/v1/search")
            or scope["path"].startswith(
                ("/v1/snapshots", "/v1/catalog", "/v1/canonical/bulk-operations", "/v2/search")
            )
        )
        if bounded and scope["method"] in ("POST", "PUT"):
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body.extend(message.get("body", b""))
                if len(body) > limit:
                    error = ErrorResponse(
                        request_id=request_id,
                        error=ErrorDetail(
                            code="PAYLOAD_TOO_LARGE",
                            message=f"Request body exceeds {limit} bytes.",
                        ),
                    )
                    await JSONResponse(error.model_dump(mode="json"), status_code=413)(
                        scope, receive, correlated_send
                    )
                    return
                if not message.get("more_body", False):
                    break
            delivered = False

            async def buffered_receive() -> Message:
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": bytes(body), "more_body": False}
                return await receive()

            await self.app(scope, buffered_receive, correlated_send)
        else:
            await self.app(scope, receive, correlated_send)
