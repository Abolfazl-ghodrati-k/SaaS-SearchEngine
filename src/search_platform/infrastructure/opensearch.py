"""Private OpenSearch adapter. Concrete generation names, strict external versions."""

import logging
import re
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

import httpx

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import canonical_json, identity, index_name, mapping
from search_platform.infrastructure.performance import current, record, timed

logger = logging.getLogger(__name__)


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

    @staticmethod
    def _cleanup_name(name: str, body: dict[str, Any]) -> None:
        owner = body["mappings"]["_meta"]
        if name != index_name(UUID(owner["generation_id"])) or not owner.get("tenant_id"):
            raise EngineFailure("CLEANUP_OWNERSHIP_CONFLICT", True)

    def observe_cleanup_index(
        self, name: str, body: dict[str, Any], expected_uuid: str | None
    ) -> str | None:
        """Absence is explicit; present resources must match ownership and incarnation."""
        self._cleanup_name(name, body)
        response = self.request("GET", f"/{name}")
        payload = response.json()
        if response.status_code == 404:
            error = payload.get("error", {})
            if error.get("type") != "index_not_found_exception" or error.get("index") != name:
                raise EngineFailure("CLEANUP_ABSENCE_UNPROVEN", True)
            return None
        if response.status_code != 200:
            raise EngineFailure(
                "CLEANUP_OBSERVATION_FAILED", response.status_code in (400, 401, 403)
            )
        if set(payload) != {name}:
            raise EngineFailure("CLEANUP_OWNERSHIP_CONFLICT", True)
        resource = payload[name]
        actual_uuid = resource.get("settings", {}).get("index", {}).get("uuid")
        if (
            not isinstance(actual_uuid, str)
            or not actual_uuid
            or (expected_uuid is not None and actual_uuid != expected_uuid)
            or resource.get("mappings", {}).get("_meta") != body["mappings"]["_meta"]
            or resource.get("aliases")
        ):
            raise EngineFailure("CLEANUP_OWNERSHIP_CONFLICT", True)
        self.verify_compiled(name, body, require_empty=False)
        return actual_uuid

    def delete_cleanup_index(
        self,
        name: str,
        body: dict[str, Any],
        expected_uuid: str | None,
        *,
        before_delete: Callable[[], None],
    ) -> str:
        """Delete one proved concrete name and reconcile acknowledged/ambiguous absence."""
        present = self.observe_cleanup_index(name, body, expected_uuid)
        if present is None:
            return "already_absent"
        before_delete()
        try:
            response = self.request("DELETE", f"/{name}")
        except EngineFailure as transport_failure:
            return self._reconcile_cleanup_delete(name, body, expected_uuid, transport_failure)
        if response.status_code == 404:
            if self.observe_cleanup_index(name, body, expected_uuid) is None:
                return "already_absent"
            raise EngineFailure("CLEANUP_DELETE_UNRECONCILED")
        if response.status_code != 200:
            failure = EngineFailure(
                "CLEANUP_DELETE_FAILED", response.status_code in (400, 401, 403)
            )
            return self._reconcile_cleanup_delete(name, body, expected_uuid, failure)
        if response.json().get("acknowledged") is not True:
            return self._reconcile_cleanup_delete(
                name, body, expected_uuid, EngineFailure("CLEANUP_DELETE_AMBIGUOUS")
            )
        if self.observe_cleanup_index(name, body, expected_uuid) is not None:
            raise EngineFailure("CLEANUP_DELETE_UNRECONCILED")
        return "deleted"

    def _reconcile_cleanup_delete(
        self,
        name: str,
        body: dict[str, Any],
        expected_uuid: str | None,
        failure: EngineFailure,
    ) -> str:
        """Observe uncertain completion without resubmitting a destructive call."""
        if failure.terminal:
            raise failure
        for attempt in range(3):
            if attempt:
                time.sleep(0.1 * attempt)
            try:
                present = self.observe_cleanup_index(name, body, expected_uuid)
            except EngineFailure as observation:
                if observation.terminal:
                    raise
                continue
            if present is None:
                logger.info(
                    "engine_delete_acknowledgement_recovered resource=%s cause=%s attempt=%s",
                    name,
                    failure.code,
                    attempt + 1,
                )
                return "deleted"
        raise failure

    @timed("opensearch")
    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        started = time.monotonic()
        performance_started = time.perf_counter()
        operation = (
            "pit_create"
            if path.endswith("/_search/point_in_time") and method == "POST"
            else "pit_close"
            if path == "/_search/point_in_time"
            else "search"
            if path == "/_search"
            else "control"
        )
        try:
            # Cluster-state operations otherwise keep the server's 30s default
            # after this adapter's 5s client wait has expired. Bound server waits
            # below the client budget; uncertain commits still require read-back.
            if method in ("PUT", "DELETE") and re.fullmatch(r"/sp-title-v1-[0-9a-f]{32}", path):
                kwargs["params"] = {
                    "cluster_manager_timeout": "2s",
                    "timeout": "2s",
                    **kwargs.get("params", {}),
                }
            limit = kwargs.pop("max_response_bytes", None)
            if limit is None:
                response = self.client.request(method, path, **kwargs)
                if method in ("PUT", "DELETE") and re.fullmatch(r"/sp-title-v1-[0-9a-f]{32}", path):
                    try:
                        payload = response.json()
                        acknowledged = (
                            payload.get("acknowledged") if isinstance(payload, dict) else None
                        )
                    except ValueError:
                        acknowledged = None
                    log_ack = logger.warning if acknowledged is False else logger.info
                    log_ack(
                        "engine_index_ack method=%s resource=%s status=%s acknowledged=%s elapsed_seconds=%.3f",
                        method,
                        path[1:],
                        response.status_code,
                        acknowledged,
                        time.monotonic() - started,
                    )
                return response
            if type(limit) is not int or limit < 1:
                raise ValueError("Invalid engine response byte budget")
            with self.client.stream(method, path, **kwargs) as response:
                content = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    if len(content) + len(chunk) > limit:
                        raise EngineFailure("ENGINE_RESPONSE_BYTE_LIMIT")
                    content.extend(chunk)
                # iter_bytes has decoded content encoding; preserve only metadata
                # needed by consumers rather than incorrectly decoding twice.
                return httpx.Response(
                    response.status_code,
                    content=bytes(content),
                    request=response.request,
                    headers={
                        "content-type": response.headers.get("content-type", "application/json")
                    },
                )
        except httpx.TransportError as exc:
            logger.warning(
                "engine_transport_failure method=%s resource=%s kind=%s elapsed_seconds=%.3f",
                method,
                path.lstrip("/").split("/", 1)[0].split("?", 1)[0],
                type(exc).__name__,
                time.monotonic() - started,
            )
            raise EngineFailure("ENGINE_UNAVAILABLE") from exc
        finally:
            record("engine." + operation, performance_started)
            record("opensearch_transport." + operation, performance_started)
            values = current.get()
            if values is not None and values.get("db_connections_active", 0):
                record("opensearch_with_connection", performance_started)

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

    def verify(self, generation: UUID, analyzer_version: str | None = None) -> str:
        response = self.request("GET", f"/{index_name(generation)}/_mapping")
        if response.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if response.status_code != 200:
            raise EngineFailure("ENGINE_UNAVAILABLE")
        actual = response.json().get(index_name(generation), {}).get("mappings", {})
        versions = (analyzer_version,) if analyzer_version is not None else ("1.0", "1.1")
        for version in versions:
            expected = mapping(generation, version)["mappings"]
            if all(actual.get(key) == expected[key] for key in ("dynamic", "properties", "_meta")):
                return version
        raise EngineFailure("GENERATION_MAPPING_MISMATCH", True)

    def verify_validation_structure(self, generation: UUID, analyzer_version: str = "1.0") -> None:
        """Verify mapping, analyzers/settings and absence of serving aliases."""
        self.ready()
        self.verify(generation, analyzer_version)
        name = index_name(generation)
        response = self.request("GET", f"/{name}/_settings")
        if response.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if response.status_code != 200:
            raise EngineFailure("ENGINE_UNAVAILABLE")
        actual = response.json().get(name, {}).get("settings", {}).get("index", {})
        expected = mapping(generation, analyzer_version)["settings"]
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

    def create(self, generation: UUID, analyzer_version: str = "1.0") -> None:
        self.ready()
        try:
            response = self.request(
                "PUT", f"/{index_name(generation)}", json=mapping(generation, analyzer_version)
            )
        except EngineFailure as failure:
            self._verify_uncertain_create(
                index_name(generation),
                failure,
                lambda: self.verify_validation_structure(generation, analyzer_version),
            )
            return
        if response.status_code >= 500 or (
            response.status_code in (200, 201) and response.json().get("acknowledged") is not True
        ):
            self._verify_uncertain_create(
                index_name(generation),
                EngineFailure("ENGINE_UNAVAILABLE"),
                lambda: self.verify_validation_structure(generation, analyzer_version),
            )
            return
        if response.status_code not in (200, 201):
            if (
                response.status_code != 400
                or response.json().get("error", {}).get("type")
                != "resource_already_exists_exception"
            ):
                raise EngineFailure("GENERATION_CREATE_FAILED")
            # The manager can know an asynchronously created index before the
            # local metadata reader sees it. Existing-name acknowledgement is
            # insufficient: prove complete structure, retaining only missing
            # or unavailable observations as retryable.
            self._verify_uncertain_create(
                index_name(generation),
                EngineFailure("ENGINE_UNAVAILABLE"),
                lambda: self.verify_validation_structure(generation, analyzer_version),
            )
            return
        self.verify(generation, analyzer_version)

    @staticmethod
    def _verify_uncertain_create(
        name: str, failure: EngineFailure, verify: Callable[[], None]
    ) -> None:
        """A lost create acknowledgement is success only after exact read-back proof."""
        if failure.code != "ENGINE_UNAVAILABLE" or failure.terminal:
            raise failure
        for attempt in range(3):
            try:
                verify()
                break
            except EngineFailure as observation:
                if observation.terminal and observation.code != "GENERATION_INDEX_MISSING":
                    raise
                if observation.code not in ("GENERATION_INDEX_MISSING", "ENGINE_UNAVAILABLE"):
                    raise
                if attempt == 2:
                    # Absence before an asynchronous cluster-state commit is
                    # retryable. Never resubmit PUT or accept partial ownership.
                    raise failure from observation
                time.sleep(0.1 * (attempt + 1))
        logger.info("engine_create_acknowledgement_recovered resource=%s", name)

    @staticmethod
    def _property_semantics(value: dict[str, Any]) -> dict[str, Any]:
        indexed_type = value.get("type")
        result = {
            "type": indexed_type,
            "index": value.get("index", True),
            "doc_values": value.get("doc_values", indexed_type != "text"),
            "analyzer": value.get("analyzer"),
        }
        handled = {"type", "index", "doc_values", "analyzer"}
        if indexed_type == "long":
            result["coerce"] = value.get("coerce", True)
            handled.add("coerce")
        if indexed_type in ("nested", "object"):
            result.update(dynamic=value.get("dynamic", True), enabled=value.get("enabled", True))
            properties = value.get("properties", {})
            result["properties"] = (
                {name: OpenSearch._property_semantics(child) for name, child in properties.items()}
                if isinstance(properties, dict)
                else properties
            )
            handled.update(("dynamic", "enabled", "properties"))
        # Unspecified parameters such as ignore_above or norms can change
        # membership/ranking. Bind them too, rather than accepting silent drift.
        result["extra"] = {key: entry for key, entry in value.items() if key not in handled}
        return result

    def verify_compiled(
        self, name: str, expected: dict[str, Any], *, require_empty: bool = True
    ) -> None:
        """Verify stable semantic structure, immutable ownership and no serving alias."""
        response = self.request("GET", f"/{name}")
        if response.status_code == 404:
            raise EngineFailure("GENERATION_INDEX_MISSING", True)
        if response.status_code != 200:
            raise EngineFailure("ENGINE_UNAVAILABLE")
        payload = response.json()
        if not isinstance(payload, dict) or set(payload) != {name}:
            raise EngineFailure("GENERATION_MAPPING_MISMATCH", True)
        resource = payload[name]
        if (
            not isinstance(resource, dict)
            or not {"mappings", "settings", "aliases"} <= resource.keys()
            or not isinstance(resource["mappings"], dict)
            or not isinstance(resource["settings"], dict)
            or not isinstance(resource["aliases"], dict)
        ):
            raise EngineFailure("GENERATION_MAPPING_MISMATCH", True)
        # One concrete-index resource proves mapping, settings and aliases
        # together; each write still obtains a fresh ownership proof.
        actual_mapping = resource.get("mappings", {})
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

        actual_settings = resource.get("settings", {}).get("index", {})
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

        if resource.get("aliases"):
            raise EngineFailure("GENERATION_ALIAS_EXPOSURE", True)

        if require_empty:
            count = self.request("GET", f"/{name}/_count")
            if count.status_code != 200:
                raise EngineFailure("ENGINE_UNAVAILABLE")
            if count.json().get("count") != 0:
                raise EngineFailure("GENERATION_INDEX_NOT_EMPTY", True)
        if int(expected["settings"].get("number_of_replicas", 0)) > 0:
            health = self.request(
                "GET",
                f"/_cluster/health/{name}",
                params={"wait_for_status": "green", "timeout": "2s"},
            )
            if health.status_code != 200 or health.json().get("status") != "green":
                raise EngineFailure("GENERATION_REPLICAS_UNAVAILABLE")

    def create_compiled(self, name: str, body: dict[str, Any]) -> None:
        """Create or recover one deterministic index, then prove its exact semantics."""
        self.ready()
        # OpenSearch 3.8 can lose nested offer hits when concurrent segments
        # run top_hits for a global suggestion aggregation. Scope the execution
        # setting to new offer indexes and preserve the compiled contract bytes.
        offers = body.get("mappings", {}).get("properties", {}).get("offers", {})
        if offers.get("type") == "nested":
            settings = {**body["settings"], "index.search.concurrent_segment_search.mode": "none"}
            body = {**body, "settings": settings}
        try:
            response = self.request("PUT", f"/{name}", json=body)
        except EngineFailure as failure:
            self._verify_uncertain_create(name, failure, lambda: self.verify_compiled(name, body))
            return
        if response.status_code >= 500 or (
            response.status_code in (200, 201) and response.json().get("acknowledged") is not True
        ):
            self._verify_uncertain_create(
                name, EngineFailure("ENGINE_UNAVAILABLE"), lambda: self.verify_compiled(name, body)
            )
            return
        already_exists = (
            response.status_code == 400
            and response.json().get("error", {}).get("type") == "resource_already_exists_exception"
        )
        if already_exists:
            self._verify_uncertain_create(
                name, EngineFailure("ENGINE_UNAVAILABLE"), lambda: self.verify_compiled(name, body)
            )
            return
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

    def write(
        self, generation: UUID, document: dict[str, Any], analyzer_version: str | None = None
    ) -> int:
        self.verify(generation, analyzer_version)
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
                or (winning == revision and source.get("incarnation") != document["incarnation"])
                or source.get("canonical_revision", 0) < document["canonical_revision"]
                or (winning == revision and source != document)
            ):
                raise EngineFailure("VERSION_CONTENT_CONFLICT", True)
            return winning
        raise EngineFailure("ENGINE_WRITE_FAILED", response.status_code in (400, 401, 403, 404))

    def search_visible(
        self, generation: UUID, document: dict[str, Any], analyzer_version: str | None = None
    ) -> bool:
        """Prove visibility through search, never through the realtime GET path."""
        self.verify(generation, analyzer_version)
        return self._search_visible_named(index_name(generation), document)

    def search_visible_compiled(
        self, name: str, document: dict[str, Any], expected: dict[str, Any]
    ) -> bool:
        self.verify_compiled(name, expected, require_empty=False)
        return self._search_visible_named(name, document)

    def _search_visible_named(self, name: str, document: dict[str, Any]) -> bool:
        response = self.request(
            "POST",
            f"/{name}/_search",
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
        return self.parse_search_candidates(response, size, tenant)

    @staticmethod
    def parse_search_candidates(
        response: httpx.Response, size: int, tenant: str
    ) -> list[dict[str, Any]]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID") from exc
        return OpenSearch.parse_candidate_payload(payload, size, tenant)

    @staticmethod
    def parse_candidate_payload(payload: Any, size: int, tenant: str) -> list[dict[str, Any]]:
        """Validate an already decoded response using the same identity contract."""
        if not isinstance(payload, dict):
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
        shards = payload.get("_shards")
        hits = payload.get("hits")
        if (
            type(payload.get("timed_out")) is not bool
            or not isinstance(shards, dict)
            or type(shards.get("failed")) is not int
            or shards["failed"] < 0
            or not isinstance(hits, dict)
            or not isinstance(hits.get("hits"), list)
        ):
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
        if payload["timed_out"] or shards["failed"]:
            raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        required = {
            "tenant_id",
            "item_id",
            "incarnation",
            "canonical_revision",
            "projection_revision",
            "projection_hash",
            "title",
        }
        if len(hits["hits"]) > size:
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
        for raw in hits["hits"]:
            if not isinstance(raw, dict):
                raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
            source = raw.get("_source")
            if (
                not isinstance(source, dict)
                or source.get("tenant_id") != tenant
                or set(source) != required
                or not all(
                    isinstance(source.get(key), str)
                    for key in ("tenant_id", "item_id", "incarnation", "projection_hash", "title")
                )
                or type(source.get("canonical_revision")) is not int
                or type(source.get("projection_revision")) is not int
                or not 1 <= source["canonical_revision"] <= 9223372036854775807
                or not 1 <= source["projection_revision"] <= 9223372036854775807
            ):
                raise EngineFailure("SEARCH_IDENTITY_CONFLICT", True)
            try:
                UUID(source["incarnation"])
            except ValueError as exc:
                raise EngineFailure("SEARCH_IDENTITY_CONFLICT", True) from exc
            if (
                not 1 <= len(source["item_id"]) <= 128
                or not 1 <= len(source["title"]) <= 1024
                or re.fullmatch(r"sha256:[0-9a-f]{64}", source["projection_hash"]) is None
                or raw.get("_id") != identity(tenant, source["item_id"])
                or source["item_id"] in seen
            ):
                raise EngineFailure("SEARCH_IDENTITY_CONFLICT", True)
            seen.add(source["item_id"])
            results.append(source)
        return results
