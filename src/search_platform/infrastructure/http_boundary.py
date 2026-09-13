"""Bound streamed request bodies before JSON parsing and attach safe correlation IDs."""

from uuid import uuid4

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from search_platform.contracts.acceptance import ErrorDetail, ErrorResponse

MAX_BODY_BYTES = 16384


class HttpBoundary:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        if scope["path"] == "/v1/canonical/mutations" and scope["method"] == "POST":
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body.extend(message.get("body", b""))
                if len(body) > MAX_BODY_BYTES:
                    error = ErrorResponse(
                        request_id=request_id,
                        error=ErrorDetail(
                            code="PAYLOAD_TOO_LARGE", message="Request body exceeds 16384 bytes."
                        ),
                    )
                    await JSONResponse(error.model_dump(mode="json"), status_code=413)(
                        scope, receive, send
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

            await self.app(scope, buffered_receive, send)
        else:
            await self.app(scope, receive, send)
