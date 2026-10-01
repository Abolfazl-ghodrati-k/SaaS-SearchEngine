"""Private OpenSearch adapter. Concrete generation names, strict external versions."""

from typing import Any
from uuid import UUID

import httpx

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import canonical_json, identity, index_name, mapping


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

    def verify_validation_structure(self, generation: UUID) -> None:
        """Verify mapping, analyzers/settings and absence of serving aliases."""
        self.ready()
        self.verify(generation)
        name = index_name(generation)
        response = self.request("GET", f"/{name}/_settings")
        if response.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if response.status_code != 200:
            raise EngineFailure("ENGINE_UNAVAILABLE")
        actual = response.json().get(name, {}).get("settings", {}).get("index", {})
        expected = mapping(generation)["settings"]
        if (
            str(actual.get("number_of_shards")) != str(expected["number_of_shards"])
            or str(actual.get("number_of_replicas")) != str(expected["number_of_replicas"])
            or canonical_json(actual.get("analysis", {})) != canonical_json(expected["analysis"])
        ):
            raise EngineFailure("GENERATION_SETTINGS_MISMATCH", True)
        aliases = self.request("GET", f"/{name}/_alias")
        if aliases.status_code != 200:
            raise EngineFailure("ENGINE_UNAVAILABLE")
        if aliases.json().get(name, {}).get("aliases"):
            raise EngineFailure("GENERATION_ALIAS_EXPOSURE", True)

    def mget(self, generation: UUID, ids: list[str]) -> list[dict[str, Any]]:
        if not ids or len(ids) > 1000:
            raise ValueError("Invalid validation read batch")
        response = self.request("POST", f"/{index_name(generation)}/_mget", json={"ids": ids})
        if response.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if response.status_code != 200:
            raise EngineFailure("ENGINE_READ_FAILED")
        documents = response.json().get("docs")
        if not isinstance(documents, list) or len(documents) != len(ids):
            raise EngineFailure("ENGINE_READ_INCOMPLETE")
        return documents

    def search_documents(self, generation: UUID, ids: list[str]) -> list[dict[str, Any]]:
        """Bulk proof that exact documents are visible through the search path."""
        if not ids or len(ids) > 1000:
            raise ValueError("Invalid validation search batch")
        response = self.request(
            "POST",
            f"/{index_name(generation)}/_search",
            json={
                "size": len(ids),
                "version": True,
                "query": {"ids": {"values": ids}},
                "sort": [{"_id": "asc"}],
            },
        )
        if response.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if response.status_code != 200:
            raise EngineFailure("ENGINE_SEARCH_FAILED")
        payload = response.json()
        if payload.get("timed_out") or payload.get("_shards", {}).get("failed", 0):
            raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")
        hits = payload.get("hits", {}).get("hits")
        if not isinstance(hits, list):
            raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")
        return hits

    def validation_counts(self, generation: UUID) -> dict[str, Any]:
        response = self.request(
            "POST",
            f"/{index_name(generation)}/_search",
            json={
                "size": 0,
                "track_total_hits": True,
                "query": {"match_all": {}},
                "aggs": {
                    "lifecycles": {"terms": {"field": "lifecycle", "size": 10}},
                    "tenants": {"terms": {"field": "tenant_id", "size": 10}},
                    "schemas": {"terms": {"field": "schema_version", "size": 10}},
                    "searchable": {"filter": {"term": {"searchable": True}}},
                },
            },
        )
        if response.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if response.status_code != 200:
            raise EngineFailure("ENGINE_SEARCH_FAILED")
        payload = response.json()
        if payload.get("timed_out") or payload.get("_shards", {}).get("failed", 0):
            raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")

        def buckets(name: str) -> dict[str, int]:
            values = payload.get("aggregations", {}).get(name, {}).get("buckets", [])
            if not isinstance(values, list):
                raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")
            return {str(value["key"]): int(value["doc_count"]) for value in values}

        total = payload.get("hits", {}).get("total", {})
        if not isinstance(total, dict) or total.get("relation") != "eq":
            raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")
        return {
            "total": int(total["value"]),
            "lifecycles": buckets("lifecycles"),
            "tenants": buckets("tenants"),
            "schemas": buckets("schemas"),
            "searchable": int(
                payload.get("aggregations", {}).get("searchable", {}).get("doc_count", -1)
            ),
        }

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

    @staticmethod
    def _property_semantics(value: dict[str, Any]) -> dict[str, Any]:
        indexed_type = value.get("type")
        return {
            "type": indexed_type,
            "index": value.get("index", True),
            "doc_values": value.get("doc_values", indexed_type != "text"),
            "analyzer": value.get("analyzer"),
        }

    def verify_compiled(
        self, name: str, expected: dict[str, Any], *, require_empty: bool = True
    ) -> None:
        """Verify stable semantic structure, immutable ownership and no serving alias."""
        mappings = self.request("GET", f"/{name}/_mapping")
        if mappings.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if mappings.status_code != 200:
            raise EngineFailure("ENGINE_UNAVAILABLE")
        actual_mapping = mappings.json().get(name, {}).get("mappings", {})
        expected_mapping = expected["mappings"]
        actual_properties = actual_mapping.get("properties", {})
        expected_properties = expected_mapping["properties"]
        if (
            actual_mapping.get("dynamic") != expected_mapping["dynamic"]
            or actual_mapping.get("_meta") != expected_mapping["_meta"]
            or set(actual_properties) != set(expected_properties)
            or any(
                self._property_semantics(actual_properties[path])
                != self._property_semantics(expected_properties[path])
                for path in expected_properties
            )
        ):
            raise EngineFailure("GENERATION_MAPPING_MISMATCH", True)

        settings = self.request("GET", f"/{name}/_settings")
        if settings.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if settings.status_code != 200:
            raise EngineFailure("ENGINE_UNAVAILABLE")
        actual_settings = settings.json().get(name, {}).get("settings", {}).get("index", {})
        expected_settings = expected["settings"]
        if (
            str(actual_settings.get("number_of_shards"))
            != str(expected_settings["number_of_shards"])
            or str(actual_settings.get("number_of_replicas"))
            != str(expected_settings["number_of_replicas"])
            or canonical_json(actual_settings.get("analysis", {}))
            != canonical_json(expected_settings.get("analysis", {}))
        ):
            raise EngineFailure("GENERATION_SETTINGS_MISMATCH", True)

        aliases = self.request("GET", f"/{name}/_alias")
        if aliases.status_code != 200:
            raise EngineFailure("ENGINE_UNAVAILABLE")
        if aliases.json().get(name, {}).get("aliases"):
            raise EngineFailure("GENERATION_ALIAS_EXPOSURE", True)

        if require_empty:
            count = self.request("GET", f"/{name}/_count")
            if count.status_code != 200:
                raise EngineFailure("ENGINE_UNAVAILABLE")
            if count.json().get("count") != 0:
                raise EngineFailure("GENERATION_INDEX_NOT_EMPTY", True)

    def create_compiled(self, name: str, body: dict[str, Any]) -> None:
        """Create or recover one deterministic index, then prove its exact semantics."""
        self.ready()
        response = self.request("PUT", f"/{name}", json=body)
        already_exists = (
            response.status_code == 400
            and response.json().get("error", {}).get("type") == "resource_already_exists_exception"
        )
        if response.status_code not in (200, 201) and not already_exists:
            raise EngineFailure(
                "GENERATION_CREATE_FAILED",
                response.status_code in (400, 401, 403, 404),
            )
        self.verify_compiled(name, body)

    def refresh(self, name: str) -> None:
        """Make acknowledged catch-up writes searchable before serving publication."""
        response = self.request("POST", f"/{name}/_refresh")
        if response.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if response.status_code != 200 or response.json().get("_shards", {}).get("failed", 0):
            raise EngineFailure("ENGINE_REFRESH_FAILED")

    def get(self, generation: UUID, tenant: str, item: str) -> dict[str, Any] | None:
        return self.get_named(index_name(generation), tenant, item)

    def get_named(self, name: str, tenant: str, item: str) -> dict[str, Any] | None:
        response = self.request("GET", f"/{name}/_doc/{identity(tenant, item)}")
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
        return self.write_named(index_name(generation), document)

    def write_compiled(self, name: str, document: dict[str, Any], expected: dict[str, Any]) -> int:
        """Write only after proving the exact plan-bound compiled index contract."""
        self.verify_compiled(name, expected, require_empty=False)
        return self.write_named(name, document)

    def write_named(self, name: str, document: dict[str, Any]) -> int:
        tenant, item = document["tenant_id"], document["item_id"]
        self.get_named(name, tenant, item)  # Collision check before changing a hashed identity.
        revision = int(document["projection_revision"])
        response = self.request(
            "PUT",
            f"/{name}/_doc/{identity(tenant, item)}",
            params={"version": revision, "version_type": "external", "refresh": "false"},
            json=document,
        )
        if response.status_code in (200, 201):
            if response.json().get("_version") != revision:
                raise EngineFailure("ENGINE_VERSION_MISMATCH", True)
            return revision
        if response.status_code == 409:
            winner = self.get_named(name, tenant, item)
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
