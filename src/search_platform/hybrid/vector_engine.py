"""Owned vector resources and strict external-version writes on the existing cluster."""

from typing import Any

import httpx

from search_platform.evaluation.contracts import hash_document
from search_platform.hybrid.vector_contract import (
    HASH_FIELD,
    VECTOR_FIELD,
    VectorTarget,
    document_version,
)
from search_platform.indexing.document import canonical_json, identity
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        value = response.json()
    except ValueError:
        raise EngineFailure("VECTOR_RESPONSE_INVALID") from None
    if not isinstance(value, dict):
        raise EngineFailure("VECTOR_RESPONSE_INVALID")
    return value


class VectorEngine:
    def __init__(self, adapter: OpenSearch) -> None:
        self.adapter = adapter

    def verify(self, target: VectorTarget, expected_uuid: str | None = None) -> str:
        response = self.adapter.request("GET", f"/{target.name}", max_response_bytes=1048576)
        if response.status_code == 404:
            raise EngineFailure("VECTOR_INDEX_MISSING")
        if response.status_code != 200:
            raise EngineFailure("VECTOR_ENGINE_UNAVAILABLE")
        try:
            payload = _json(response)
            if not isinstance(payload, dict) or set(payload) != {target.name}:
                raise ValueError()
            resource = payload[target.name]
            mapping, expected = resource["mappings"], target.mapping
            settings = resource["settings"]["index"]
            actual_uuid = settings["uuid"]
            expected_properties = expected["mappings"]["properties"]
            properties = mapping["properties"]
            if (
                not isinstance(actual_uuid, str)
                or not actual_uuid
                or not isinstance(resource.get("aliases"), dict)
                or resource["aliases"]
                or expected_uuid is not None
                and actual_uuid != expected_uuid
                or mapping.get("_meta") != expected["mappings"]["_meta"]
                or mapping.get("dynamic") != "strict"
                or mapping.get("_source") != expected["mappings"]["_source"]
                or set(properties) != set(expected_properties)
                or str(settings.get("knn")).lower() != "true"
                or any(
                    str(settings.get(key)) != str(expected["settings"][key])
                    for key in ("number_of_shards", "number_of_replicas")
                )
                or canonical_json(settings.get("analysis", {}))
                != canonical_json(expected["settings"].get("analysis", {}))
            ):
                raise ValueError()
            for name, definition in expected_properties.items():
                if name == VECTOR_FIELD:
                    actual = properties[name]
                    if any(
                        actual.get(key) != definition[key]
                        for key in ("type", "dimension", "method")
                    ):
                        raise ValueError()
                    if (
                        set(actual) - {"type", "dimension", "method", "data_type"}
                        or actual.get("data_type", "float") != "float"
                    ):
                        raise ValueError()
                elif OpenSearch._property_semantics(
                    properties[name]
                ) != OpenSearch._property_semantics(definition):
                    raise ValueError()
            return actual_uuid
        except (ValueError, KeyError, TypeError, AttributeError):
            raise EngineFailure("VECTOR_INDEX_IDENTITY_MISMATCH", True) from None

    def ensure(self, target: VectorTarget, expected_uuid: str | None) -> str:
        try:
            return self.verify(target, expected_uuid)
        except EngineFailure as exc:
            if exc.code != "VECTOR_INDEX_MISSING" or expected_uuid is not None:
                raise
        try:
            response = self.adapter.request(
                "PUT",
                f"/{target.name}",
                json=target.mapping,
                params={"cluster_manager_timeout": "2s", "timeout": "2s"},
            )
            if response.status_code not in (200, 201, 400):
                raise EngineFailure("VECTOR_INDEX_CREATE_FAILED")
            if response.status_code == 400:
                error = _json(response).get("error")
                if (
                    not isinstance(error, dict)
                    or error.get("type") != "resource_already_exists_exception"
                ):
                    raise EngineFailure("VECTOR_INDEX_CREATE_FAILED", True)
        except EngineFailure as exc:
            if exc.terminal:
                raise
            # Lost acknowledgement is recoverable only by exact read-back, never a second PUT.
        return self.verify(target, expected_uuid)

    def write(
        self, target: VectorTarget, physical_uuid: str, body: dict[str, Any], version: int
    ) -> bool:
        if (
            body.get("tenant_id") != target.tenant_id
            or version != document_version(body["projection_revision"], VECTOR_FIELD in body)
            or body.get(HASH_FIELD)
            != hash_document({key: value for key, value in body.items() if key != HASH_FIELD})
        ):
            raise ValueError("vector document envelope or external version mismatch")
        self.verify(target, physical_uuid)
        item = identity(target.tenant_id, body["item_id"])
        path = f"/{target.name}/_doc/{item}"
        try:
            response = self.adapter.request(
                "PUT", path, json=body, params={"version_type": "external", "version": version}
            )
            if response.status_code in (200, 201):
                payload = _json(response)
                if (
                    payload.get("_index") != target.name
                    or payload.get("_id") != item
                    or payload.get("_version") != version
                ):
                    raise EngineFailure("VECTOR_WRITE_ACK_INVALID")
                return True
            if response.status_code != 409:
                raise EngineFailure("VECTOR_WRITE_FAILED", response.status_code in (400, 401, 403))
        except EngineFailure as exc:
            if exc.terminal:
                raise
        # Reconcile a duplicate or ambiguous write without permitting older content to overwrite.
        observed = self.adapter.request("GET", path)
        if observed.status_code != 200:
            raise EngineFailure("VECTOR_WRITE_UNPROVEN")
        payload = _json(observed)
        if payload.get("_index") != target.name or payload.get("_id") != item:
            raise EngineFailure("VECTOR_WRITE_UNPROVEN", True)
        if type(payload.get("_version")) is int and payload["_version"] > version:
            return False
        source = payload.get("_source")
        if (
            payload.get("_version") != version
            or not isinstance(source, dict)
            or source.get(HASH_FIELD) != body[HASH_FIELD]
        ):
            raise EngineFailure("VECTOR_WRITE_CONFLICT", True)
        return True

    def refresh(self, target: VectorTarget, physical_uuid: str) -> None:
        self.verify(target, physical_uuid)
        response = self.adapter.request("POST", f"/{target.name}/_refresh")
        if response.status_code != 200:
            raise EngineFailure("VECTOR_REFRESH_FAILED")
        shards = _json(response).get("_shards", {})
        if (
            not isinstance(shards, dict)
            or type(shards.get("failed")) is not int
            or shards["failed"] != 0
            or type(shards.get("total")) is not int
            or shards["total"] < 1
            or type(shards.get("successful")) is not int
            or shards["successful"] != shards["total"]
        ):
            raise EngineFailure("VECTOR_REFRESH_INCOMPLETE")
