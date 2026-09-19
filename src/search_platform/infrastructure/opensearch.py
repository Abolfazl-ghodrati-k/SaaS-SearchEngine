"""Private OpenSearch adapter. Concrete generation names, strict external versions."""

from typing import Any
from uuid import UUID

import httpx

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import identity, index_name, mapping


class EngineFailure(Exception):
    def __init__(self, code: str, terminal: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.terminal = terminal


class OpenSearch:
    def __init__(self, settings: Settings) -> None:
        if settings.opensearch_password is None:
            raise ValueError("OpenSearch credentials required")
        self.client = httpx.Client(
            base_url=settings.opensearch_url,
            auth=(settings.opensearch_username, settings.opensearch_password.get_secret_value()),
            verify=settings.opensearch_verify_certs,
            timeout=5,
            trust_env=False,
        )

    def close(self) -> None:
        self.client.close()

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return self.client.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise EngineFailure("ENGINE_UNAVAILABLE") from exc

    def ready(self) -> None:
        response = self.request(
            "GET", "/_cluster/health", params={"wait_for_status": "yellow", "timeout": "2s"}
        )
        if (
            response.status_code != 200
            or response.json().get("status") not in ("yellow", "green")
            or response.json().get("timed_out")
        ):
            raise EngineFailure("ENGINE_UNAVAILABLE")

    def verify(self, generation: UUID) -> None:
        response = self.request("GET", f"/{index_name(generation)}/_mapping")
        if response.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if response.status_code != 200:
            raise EngineFailure("ENGINE_UNAVAILABLE")
        expected = mapping(generation)["mappings"]
        actual = response.json().get(index_name(generation), {}).get("mappings", {})
        if any(actual.get(key) != expected[key] for key in ("dynamic", "properties", "_meta")):
            raise EngineFailure("GENERATION_MAPPING_MISMATCH", True)

    def create(self, generation: UUID) -> None:
        self.ready()
        response = self.request("PUT", f"/{index_name(generation)}", json=mapping(generation))
        if response.status_code not in (200, 201):
            if (
                response.status_code != 400
                or response.json().get("error", {}).get("type")
                != "resource_already_exists_exception"
            ):
                raise EngineFailure("GENERATION_CREATE_FAILED")
        self.verify(generation)

    def get(self, generation: UUID, tenant: str, item: str) -> dict[str, Any] | None:
        response = self.request("GET", f"/{index_name(generation)}/_doc/{identity(tenant, item)}")
        if response.status_code == 404 and response.json().get("found") is False:
            return None
        if response.status_code != 200:
            raise EngineFailure("ENGINE_READ_FAILED")
        result: dict[str, Any] = response.json()
        source = result.get("_source", {})
        if source.get("tenant_id") != tenant or source.get("item_id") != item:
            raise EngineFailure("DOCUMENT_IDENTITY_CONFLICT", True)
        return result

    def write(self, generation: UUID, document: dict[str, Any]) -> int:
        self.verify(generation)
        tenant, item = document["tenant_id"], document["item_id"]
        self.get(generation, tenant, item)  # Collision check before changing a hashed identity.
        revision = int(document["projection_revision"])
        response = self.request(
            "PUT",
            f"/{index_name(generation)}/_doc/{identity(tenant, item)}",
            params={"version": revision, "version_type": "external", "refresh": "false"},
            json=document,
        )
        if response.status_code in (200, 201):
            if response.json().get("_version") != revision:
                raise EngineFailure("ENGINE_VERSION_MISMATCH", True)
            return revision
        if response.status_code == 409:
            winner = self.get(generation, tenant, item)
            if winner is None:
                raise EngineFailure("VERSION_PROOF_UNAVAILABLE")
            source = winner["_source"]
            winning = int(winner["_version"])
            if (
                winning < revision
                or source.get("projection_revision") != winning
                or source.get("incarnation") != document["incarnation"]
                or source.get("canonical_revision", 0) < document["canonical_revision"]
                or (winning == revision and source != document)
            ):
                raise EngineFailure("VERSION_CONTENT_CONFLICT", True)
            return winning
        raise EngineFailure("ENGINE_WRITE_FAILED", response.status_code in (400, 401, 403, 404))

    def search_visible(self, generation: UUID, document: dict[str, Any]) -> bool:
        """Prove visibility through search, never through the realtime GET path."""
        self.verify(generation)
        response = self.request(
            "POST",
            f"/{index_name(generation)}/_search",
            json={
                "size": 2,
                "query": {
                    "bool": {
                        "filter": [
                            {"term": {"tenant_id": document["tenant_id"]}},
                            {"term": {"item_id": document["item_id"]}},
                            {"term": {"incarnation": document["incarnation"]}},
                            {"term": {"projection_revision": document["projection_revision"]}},
                            {"term": {"canonical_revision": document["canonical_revision"]}},
                            {"term": {"projection_hash": document["projection_hash"]}},
                        ]
                    }
                },
            },
        )
        if response.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if response.status_code != 200:
            raise EngineFailure("ENGINE_SEARCH_FAILED")
        hits = response.json().get("hits", {}).get("hits", [])
        if not hits:
            return False
        if len(hits) != 1 or hits[0].get("_source") != document:
            raise EngineFailure("VISIBILITY_CONTENT_CONFLICT", True)
        return True

    def lexical_search(
        self, generation: UUID, tenant: str, query: str, *, size: int = 20
    ) -> list[dict[str, Any]]:
        """Search one concrete generation with mandatory public eligibility filters."""
        if not 1 <= size <= 100:
            raise ValueError("Invalid search result limit")
        response = self.request(
            "POST",
            f"/{index_name(generation)}/_search",
            json={
                "size": size,
                "_source": [
                    "tenant_id",
                    "item_id",
                    "incarnation",
                    "canonical_revision",
                    "projection_revision",
                    "projection_hash",
                    "title",
                ],
                "query": {
                    "bool": {
                        "must": [{"match": {"title": {"query": query}}}],
                        "filter": [
                            {"term": {"tenant_id": tenant}},
                            {"term": {"lifecycle": "active"}},
                            {"term": {"searchable": True}},
                        ],
                    }
                },
                "sort": [{"_score": "desc"}, {"item_id": "asc"}],
            },
        )
        if response.status_code != 200:
            raise EngineFailure("ENGINE_SEARCH_FAILED")
        payload = response.json()
        if payload.get("timed_out") or payload.get("_shards", {}).get("failed", 0):
            raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")
        results: list[dict[str, Any]] = []
        required = {
            "tenant_id",
            "item_id",
            "incarnation",
            "canonical_revision",
            "projection_revision",
            "projection_hash",
            "title",
        }
        for raw in payload.get("hits", {}).get("hits", []):
            source = raw.get("_source")
            if (
                not isinstance(source, dict)
                or source.get("tenant_id") != tenant
                or set(source) != required
                or not isinstance(source.get("canonical_revision"), int)
                or not isinstance(source.get("projection_revision"), int)
            ):
                raise EngineFailure("SEARCH_IDENTITY_CONFLICT", True)
            results.append(source)
        return results
