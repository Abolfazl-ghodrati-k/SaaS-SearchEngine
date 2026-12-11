"""Cancelable async HTTP branches for the private Step 4 query SDK."""

import json
import math
from typing import Any
from uuid import UUID

import httpx

from search_platform.configuration.hybrid_query import QuerySettings
from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.hybrid.ann import query as ann_query
from search_platform.hybrid.query_contract import Candidate, QueryContext
from search_platform.hybrid.vector_contract import (
    INPUT_FIELD,
    SOURCE_FIELD,
    VECTOR_FIELD,
    VectorTarget,
)
from search_platform.indexing.document import canonical_json, identity, index_name
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.candidates import complete_shards, freeze_time
from search_platform.search.normalization import normalize_query_text
from search_platform.search.profile import compile_query


def verify_metadata(payload: dict[str, Any], target: VectorTarget, physical_uuid: str) -> None:
    """Mirror Step 3's metadata contract without changing files under independent QA."""
    try:
        if set(payload) != {target.name}:
            raise ValueError()
        resource, expected = payload[target.name], target.mapping
        mapping, settings = resource["mappings"], resource["settings"]["index"]
        properties, wanted = mapping["properties"], expected["mappings"]["properties"]
        if (
            settings["uuid"] != physical_uuid
            or resource["aliases"] != {}
            or mapping.get("_meta") != expected["mappings"]["_meta"]
            or mapping.get("_source") != expected["mappings"]["_source"]
            or mapping.get("dynamic") != "strict"
            or set(properties) != set(wanted)
            or str(settings.get("knn")).lower() != "true"
            or any(
                str(settings.get(key)) != str(expected["settings"][key])
                for key in ("number_of_shards", "number_of_replicas")
            )
            or canonical_json(settings.get("analysis", {}))
            != canonical_json(expected["settings"].get("analysis", {}))
        ):
            raise ValueError()
        for key, definition in wanted.items():
            actual = properties[key]
            if key == VECTOR_FIELD:
                if (
                    any(
                        actual.get(field) != definition[field]
                        for field in ("type", "dimension", "method")
                    )
                    or set(actual) - {"type", "dimension", "method", "data_type"}
                    or actual.get("data_type", "float") != "float"
                ):
                    raise ValueError()
            elif OpenSearch._property_semantics(actual) != OpenSearch._property_semantics(
                definition
            ):
                raise ValueError()
    except (ValueError, KeyError, TypeError, AttributeError):
        raise EngineFailure("HYBRID_VECTOR_METADATA_INVALID") from None


def parse_hits(
    payload: dict[str, Any], context: QueryContext, maximum: int, *, semantic: bool
) -> tuple[Candidate, ...]:
    try:
        if payload.get("timed_out") is not False or payload.get("terminated_early", False):
            raise ValueError()
        complete_shards(payload)
        hits = payload["hits"]["hits"]
        if not isinstance(hits, list) or len(hits) > maximum:
            raise ValueError()
        expected = {
            "tenant_id",
            "item_id",
            "incarnation",
            "projection_revision",
            "projection_hash",
            SOURCE_FIELD if semantic else "source_id",
        }
        if semantic:
            expected.add(INPUT_FIELD)
        values = []
        seen: set[str] = set()
        name = context.target.name if semantic and context.target else context.physical_index
        for hit in hits:
            source = hit["_source"]
            if (
                not isinstance(source, dict)
                or set(source) != expected
                or hit["_index"] != name
                or type(hit["_score"]) not in (int, float)
            ):
                raise ValueError()
            value = Candidate(
                tenant_id=source["tenant_id"],
                source_id=source[SOURCE_FIELD if semantic else "source_id"],
                item_id=source["item_id"],
                incarnation=UUID(source["incarnation"]),
                projection_revision=source["projection_revision"],
                projection_hash=source["projection_hash"],
                score=hit["_score"],
                input_sha256=source[INPUT_FIELD] if semantic else None,
            )
            if (
                value.tenant_id != context.tenant_id
                or value.source_id not in context.source_ids
                or value.item_id in seen
                or hit["_id"] != identity(context.tenant_id, value.item_id)
            ):
                raise ValueError()
            values.append(value)
            seen.add(value.item_id)
        return tuple(values)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise EngineFailure("HYBRID_CANDIDATE_RESPONSE_INVALID") from None


class QueryHTTP:
    def __init__(
        self,
        application: Settings,
        settings: QuerySettings,
        *,
        search_client: httpx.AsyncClient | None = None,
        embedding_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.application, self.settings = application, settings
        self._search, self._embedding = search_client, embedding_client
        self._owned: list[httpx.AsyncClient] = []

    async def aclose(self) -> None:
        for client in self._owned:
            await client.aclose()
        self._owned.clear()

    def _search_client(self) -> httpx.AsyncClient:
        if self._search is None:
            if self.application.opensearch_password is None:
                raise EngineFailure("HYBRID_ENGINE_CREDENTIALS_REQUIRED")
            self._search = httpx.AsyncClient(
                base_url=self.application.opensearch_url,
                auth=(
                    self.application.opensearch_username,
                    self.application.opensearch_password.get_secret_value(),
                ),
                verify=self.application.opensearch_verify_certs,
                trust_env=False,
                follow_redirects=False,
                timeout=5,
                limits=httpx.Limits(
                    max_connections=2 * self.settings.search_hybrid_query_concurrency
                ),
            )
            self._owned.append(self._search)
        return self._search

    def _embedding_client(self) -> httpx.AsyncClient:
        if self._embedding is None:
            self._embedding = httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                timeout=self.settings.search_hybrid_embedding_timeout_seconds,
                limits=httpx.Limits(max_connections=self.settings.search_hybrid_query_concurrency),
            )
            self._owned.append(self._embedding)
        return self._embedding

    async def _json(
        self, client: httpx.AsyncClient, method: str, url: str, maximum: int, **kwargs: Any
    ) -> dict[str, Any]:
        try:
            async with client.stream(
                method,
                url,
                headers={"Accept-Encoding": "identity"},
                follow_redirects=False,
                **kwargs,
            ) as response:
                if (
                    response.status_code != 200
                    or response.headers.get("content-encoding", "identity") != "identity"
                ):
                    raise EngineFailure("HYBRID_DEPENDENCY_UNAVAILABLE")
                content = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=8192):
                    if len(content) + len(chunk) > maximum:
                        raise EngineFailure("HYBRID_RESPONSE_BYTE_LIMIT")
                    content.extend(chunk)
            payload = json.loads(content)
            if not isinstance(payload, dict):
                raise ValueError()
            return payload
        except (httpx.HTTPError, ValueError, UnicodeError):
            raise EngineFailure("HYBRID_DEPENDENCY_RESPONSE_INVALID") from None

    async def lexical(
        self, context: QueryContext, request: ProfileSearchRequest
    ) -> tuple[Candidate, ...]:
        if context.physical_index != index_name(context.generation_id):
            raise ValueError("lexical generation identity mismatch")
        body, _, _ = compile_query(
            context.artifact,
            request,
            context.tenant_id,
            minimum_text_terms=self.settings.search_hybrid_lexical_min_terms,
        )
        body["query"]["bool"]["filter"].append({"terms": {"source_id": list(context.source_ids)}})
        if context.suppressed_items:
            body["query"]["bool"]["must_not"] = [
                {"terms": {"item_id": list(context.suppressed_items)}}
            ]
        body = freeze_time(body, context.now.isoformat())
        body.update(
            size=self.settings.search_hybrid_lexical_candidates,
            track_total_hits=False,
            timeout=f"{self.settings.search_hybrid_query_timeout_ms}ms",
            _source=[
                "tenant_id",
                "source_id",
                "item_id",
                "incarnation",
                "projection_revision",
                "projection_hash",
            ],
        )
        payload = await self._json(
            self._search_client(),
            "POST",
            f"/{context.physical_index}/_search",
            self.settings.search_hybrid_vector_response_bytes,
            params={"allow_partial_search_results": "false"},
            json=body,
        )
        return parse_hits(
            payload, context, self.settings.search_hybrid_lexical_candidates, semantic=False
        )

    async def semantic(
        self, context: QueryContext, request: ProfileSearchRequest
    ) -> tuple[Candidate, ...]:
        if (
            not self.settings.search_hybrid_enabled
            or not self.settings.search_hybrid_vector_enabled
            or not self.settings.search_hybrid_query_enabled
            or request.protected_identifiers
        ):
            return ()
        target = context.target
        if (
            target is None
            or context.physical_uuid is None
            or self.settings.search_hybrid_embedding_url is None
        ):
            raise EngineFailure("HYBRID_SEMANTIC_UNAVAILABLE")
        manifest = target.manifest
        payload = await self._json(
            self._embedding_client(),
            "POST",
            self.settings.search_hybrid_embedding_url,
            self.settings.search_hybrid_embedding_response_bytes,
            json={
                "model": manifest.model_id,
                "input": [manifest.query_prefix + normalize_query_text(request.q)],
                "encoding_format": "float",
            },
        )
        try:
            rows = payload["data"]
            if (
                payload.get("model") != manifest.model_id
                or not isinstance(rows, list)
                or len(rows) != 1
            ):
                raise ValueError()
            row = rows[0]
            vector = row["embedding"]
            if (
                type(row["index"]) is not int
                or row["index"] != 0
                or not isinstance(vector, list)
                or len(vector) != manifest.dimensions
            ):
                raise ValueError()
            if any(type(value) not in (int, float) or not math.isfinite(value) for value in vector):
                raise ValueError()
            norm = math.hypot(*vector)
            if not math.isfinite(norm) or norm == 0:
                raise ValueError()
            vector = [value / norm for value in vector]
        except (ValueError, KeyError, TypeError, OverflowError):
            raise EngineFailure("HYBRID_QUERY_EMBEDDING_INVALID") from None
        metadata = await self._json(self._search_client(), "GET", "/" + target.name, 1048576)
        verify_metadata(metadata, target, context.physical_uuid)
        body = ann_query(
            target,
            request,
            vector,
            manifest.space_id,
            context.source_ids,
            context.now,
            self.settings,
        )
        if context.suppressed_items:
            body["query"]["knn"][VECTOR_FIELD]["filter"]["bool"]["must_not"] = [
                {"terms": {"item_id": list(context.suppressed_items)}}
            ]
        payload = await self._json(
            self._search_client(),
            "POST",
            f"/{target.name}/_search",
            self.settings.search_hybrid_vector_response_bytes,
            params={"allow_partial_search_results": "false"},
            json=body,
        )
        return parse_hits(
            payload, context, self.settings.search_hybrid_ann_candidates, semantic=True
        )
