"""HTTP clients used by the connector's source and public Core boundaries."""

from typing import Any, Protocol

import httpx

from search_platform.connectors.unversioned_rest.models import Enumeration, SourceItem


class RemoteError(Exception):
    def __init__(self, status: int, code: str, *, retryable: bool = False):
        super().__init__(code)
        self.status = status
        self.code = code
        self.retryable = retryable


class Source(Protocol):
    def get_item(self, item_id: str) -> SourceItem | None: ...

    def enumerate_items(self) -> Enumeration: ...


class Platform(Protocol):
    def entity(self, item_id: str) -> dict[str, Any] | None: ...

    def checkpoint(self) -> dict[str, Any]: ...

    def mutate(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def create_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def put_chunk(
        self, snapshot_id: str, number: int, payload: dict[str, Any]
    ) -> dict[str, Any]: ...

    def complete_snapshot(self, snapshot_id: str, payload: dict[str, Any]) -> dict[str, Any]: ...

    def apply_snapshot(self, snapshot_id: str) -> dict[str, Any]: ...

    def snapshot_apply(self, snapshot_id: str) -> dict[str, Any]: ...


class _Http:
    def __init__(self, base_url: str, token: str | None = None, timeout: float = 5.0):
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        self.client = httpx.Client(base_url=base_url, headers=headers, timeout=timeout)

    def request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            response = self.client.request(method, path, json=payload)
        except httpx.TransportError as exc:
            raise RemoteError(503, "TRANSPORT_INTERRUPTION", retryable=True) from exc
        if response.status_code >= 400:
            body = response.json() if response.content else {}
            error = body.get("error", body)
            raise RemoteError(
                response.status_code,
                str(error.get("code", "REMOTE_FAILURE")),
                retryable=response.status_code >= 500 or bool(error.get("retryable")),
            )
        return dict(response.json())


class RestSourceClient(_Http):
    def get_item(self, item_id: str) -> SourceItem | None:
        try:
            return SourceItem.model_validate(self.request("GET", f"/items/{item_id}"))
        except RemoteError as exc:
            if exc.status == 404:
                return None
            raise

    def enumerate_items(self) -> Enumeration:
        return Enumeration.model_validate(self.request("GET", "/items"))


class PublicPlatformClient(_Http):
    def entity(self, item_id: str) -> dict[str, Any] | None:
        try:
            return self.request("GET", f"/v1/canonical/entities/item/{item_id}")
        except RemoteError as exc:
            if exc.status == 404:
                return None
            raise

    def checkpoint(self) -> dict[str, Any]:
        return self.request("GET", "/v1/canonical/scopes/items/checkpoint")

    def mutate(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/v1/canonical/mutations", payload)

    def create_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/v1/snapshots", payload)

    def put_chunk(self, snapshot_id: str, number: int, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("PUT", f"/v1/snapshots/{snapshot_id}/chunks/{number}", payload)

    def complete_snapshot(self, snapshot_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", f"/v1/snapshots/{snapshot_id}/complete", payload)

    def apply_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        return self.request("POST", f"/v1/snapshots/{snapshot_id}/apply")

    def snapshot_apply(self, snapshot_id: str) -> dict[str, Any]:
        return self.request("GET", f"/v1/snapshots/{snapshot_id}/apply")
