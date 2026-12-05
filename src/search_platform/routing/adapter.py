"""Trusted, default-off routing around the existing authenticated paid-search boundary.

The embedding service supplies authenticated Claims, a durable repository and
callbacks that own authentication, admission, billing, refunds and cursor cleanup.
This module introduces no HTTP route and never charges, refunds or retries search.
"""

import asyncio
import math
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from typing import Protocol
from uuid import UUID

import httpx
from pydantic import SecretStr

from search_platform.contracts.contextual_facets import ContextRelease
from search_platform.contracts.errors import AcceptanceError
from search_platform.routing.contracts import (
    MAX_RESPONSE_BYTES,
    AdapterResponse,
    Decision,
    RoutedResponse,
    RouteInput,
)
from search_platform.tenancy.authentication import Claims

SearchCallback = Callable[[Claims, RouteInput, Decision], Awaitable[AdapterResponse]]
ReleaseCallback = Callable[[Claims, str], Awaitable[AdapterResponse]]
CredentialProvider = Callable[[Claims], SecretStr]


class RoutingRepository(Protocol):
    """Every resolve must commit its decision before returning to the adapter."""

    async def resolve(self, claims: Claims, request: RouteInput, *, enabled: bool) -> Decision: ...

    async def finish(
        self, claims: Claims, request: RouteInput, decision: Decision, response: AdapterResponse
    ) -> None: ...

    async def release_target(self, claims: Claims, journey_id: UUID, context: str) -> str: ...


def _positive_timeout(value: float) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError("A finite positive timeout is required")
    return value


class RoutingAdapter:
    """Dispatch exactly once using the durably captured target.

    ``enabled`` is sampled once before resolve. The repository still honors
    admitted journeys and paid-key retries when that value becomes false. A/A is
    represented by decisions whose actual target is incumbent for both arms.
    Observer awaiting stays in the caller's task with a finite deadline. It cannot
    replace a completed paid response or trigger a second backend invocation.
    """

    def __init__(
        self,
        repository: RoutingRepository,
        incumbent: SearchCallback,
        candidate: SearchCallback | None = None,
        *,
        incumbent_release: ReleaseCallback | None = None,
        candidate_release: ReleaseCallback | None = None,
        enabled: bool | Callable[[], bool] = False,
        observer_timeout_seconds: float = 1.0,
    ) -> None:
        self._repository = repository
        self._incumbent = incumbent
        self._candidate = candidate
        self._incumbent_release = incumbent_release
        self._candidate_release = candidate_release
        self._enabled = enabled
        self._observer_timeout = _positive_timeout(observer_timeout_seconds)

    def _enabled_now(self) -> bool:
        enabled = self._enabled() if callable(self._enabled) else self._enabled
        if type(enabled) is not bool:
            raise ValueError("Routing enablement must be a boolean")
        return enabled

    async def _finish(
        self, claims: Claims, request: RouteInput, decision: Decision, response: AdapterResponse
    ) -> bool:
        try:
            async with asyncio.timeout(self._observer_timeout):
                await self._repository.finish(claims, request, decision, response)
            return True
        except (Exception, asyncio.CancelledError):
            # This bounds the async wait, not an underlying synchronous DB call.
            # The repository owns driver/server deadlines and ambiguous commits.
            # Observer failure cannot cause another paid backend invocation.
            return False

    async def search(self, claims: Claims, request: RouteInput) -> RoutedResponse:
        # Isolate authenticated authority and nested mutable query models from
        # caller mutation while resolve awaits. Python mode retains SecretStr;
        # exclude_unset retains the exact public-body/measurement fingerprint.
        claims = Claims.model_validate(claims.model_dump(mode="python"))
        payload = request.model_dump(mode="python", exclude_unset=True)
        payload["idempotency_key"] = SecretStr(request.idempotency_key.get_secret_value())
        request = RouteInput.model_validate(payload)
        # Deliberately outside the backend exception handler. An ambiguous commit
        # must fail closed; the repository retains any committed denominator row.
        decision = await self._repository.resolve(claims, request, enabled=self._enabled_now())
        if (
            decision.tenant_id != claims.tenant_id
            or decision.source_id != claims.source_id
            or decision.session_id != request.session_id
        ):
            raise AcceptanceError(
                403, "ROUTING_SCOPE_MISMATCH", "The routing decision belongs to another scope."
            )
        try:
            callback: SearchCallback | None
            if decision.target == "incumbent":
                callback = self._incumbent
            elif decision.target == "candidate":
                callback = self._candidate
            else:
                callback = None
            if callback is None:
                raise AcceptanceError(
                    503, "ROUTING_BACKEND_UNAVAILABLE", "The pinned search backend is unavailable."
                )
            response = await callback(claims, request, decision)
        except asyncio.CancelledError:
            await self._finish(
                claims, request, decision, AdapterResponse(status_code=499, body=b"")
            )
            raise
        except Exception as error:
            status = error.status if isinstance(error, AcceptanceError) else 500
            if type(status) is not int or not 100 <= status <= 599:
                status = 500
            if isinstance(error, (TimeoutError, httpx.TimeoutException)):
                status = 504
            await self._finish(
                claims, request, decision, AdapterResponse(status_code=status, body=b"")
            )
            raise
        recorded = await self._finish(claims, request, decision, response)
        return RoutedResponse(response=response, decision=decision, observer_recorded=recorded)

    async def release(self, claims: Claims, journey_id: UUID, context: str) -> AdapterResponse:
        """Release only the owned, bound backend context, independent of the switch.

        There is deliberately no fallback if lookup or the original backend fails.
        The backend's existing context release remains free and authenticates the
        caller. Successful release can be repeated under that backend's contract.
        """
        claims = Claims.model_validate(claims.model_dump(mode="python"))
        if not isinstance(journey_id, UUID):
            raise ValueError("A routing journey UUID is required")
        context = ContextRelease(context=context).context
        target = await self._repository.release_target(claims, journey_id, context)
        if target == "incumbent":
            callback = self._incumbent_release
        elif target == "candidate":
            callback = self._candidate_release
        else:
            callback = None
        if callback is None:
            raise AcceptanceError(
                503, "ROUTING_BACKEND_UNAVAILABLE", "The pinned release backend is unavailable."
            )
        return await callback(claims, context)


class PaidV2HTTPBackend:
    """Optional concrete callback to an operator-configured existing paid V2 API.

    The AsyncClient and origin are trusted deployment configuration. Credentials
    come from a closure that must select credentials for the supplied Claims;
    request input can never select a server or supply another tenant's credential.
    Redirects are disabled so credentials cannot escape the configured origin.
    Transport timeouts have ambiguous delivery semantics: retain the original key
    and retry the same pinned backend. No incumbent fallback or refund is issued.
    The caller owns the AsyncClient lifecycle.
    """

    MAX_BODY_BYTES = MAX_RESPONSE_BYTES

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        base_url: str,
        credential: CredentialProvider,
        timeout_seconds: float = 30.0,
    ) -> None:
        origin = httpx.URL(base_url)
        if (
            origin.scheme not in ("http", "https")
            or not origin.host
            or origin.userinfo
            or origin.query
            or origin.fragment
            or origin.path not in ("", "/")
        ):
            raise ValueError("The paid backend must be a configured HTTP origin")
        self._client = client
        self._origin = origin
        self._credential = credential
        self._timeout = _positive_timeout(timeout_seconds)

    async def _post(
        self,
        claims: Claims,
        path: str,
        payload: dict[str, object],
        extra_headers: dict[str, str],
    ) -> AdapterResponse:
        headers = {
            "Authorization": "Bearer " + self._credential(claims).get_secret_value(),
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            **extra_headers,
        }
        url = self._origin.join(path)
        outgoing = self._client.build_request(
            "POST", url, json=payload, headers=headers, timeout=self._timeout
        )
        # An injected pooled client may carry unrelated default headers, cookies
        # or query parameters. Only the credential closure supplies authority;
        # only this decision supplies the paid key and measurement reference.
        outgoing.url = url
        outgoing.headers.pop("Cookie", None)
        for name in ("Idempotency-Key", "X-Search-Measurement"):
            if name not in extra_headers:
                outgoing.headers.pop(name, None)
        # Read wire bytes to preserve Content-Encoding and Content-Length along
        # with the exact response body. Identity is requested for observer joins.
        async with asyncio.timeout(self._timeout):
            response = await self._client.send(
                outgoing, auth=None, stream=True, follow_redirects=False
            )
            async with aclosing(response):
                body = bytearray()
                async for chunk in response.aiter_raw():
                    if len(body) + len(chunk) > self.MAX_BODY_BYTES:
                        raise AcceptanceError(
                            502,
                            "ROUTING_BACKEND_RESPONSE_TOO_LARGE",
                            "The search backend response exceeds the adapter limit.",
                        )
                    body.extend(chunk)
                return AdapterResponse(
                    status_code=response.status_code,
                    body=bytes(body),
                    headers=tuple(
                        (key.decode("latin-1"), value.decode("latin-1"))
                        for key, value in response.headers.raw
                    ),
                )

    async def __call__(
        self, claims: Claims, request: RouteInput, decision: Decision
    ) -> AdapterResponse:
        headers = {"Idempotency-Key": request.idempotency_key.get_secret_value()}
        if decision.measurement_reference is not None:
            headers["X-Search-Measurement"] = decision.measurement_reference
        return await self._post(
            claims,
            "/v2/search",
            request.search.model_dump(mode="json", exclude_unset=True),
            headers,
        )

    async def release(self, claims: Claims, context: str) -> AdapterResponse:
        # Use the existing bounded request contract; never issue a search charge.
        payload = ContextRelease(context=context)
        return await self._post(
            claims, "/v2/search/contexts/release", payload.model_dump(mode="json"), {}
        )
