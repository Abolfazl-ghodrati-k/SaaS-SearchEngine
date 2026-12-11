"""Private provisional ANN candidates; caller owns authentication and final serving proofs.

No public route calls this module in Step 3. It never charges, paginates or claims totals.
"""

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from search_platform.configuration.hybrid import HybridSettings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.hybrid.contracts import CapturedVector
from search_platform.hybrid.vector_contract import (
    INPUT_FIELD,
    SOURCE_FIELD,
    VECTOR_FIELD,
    VectorTarget,
)
from search_platform.hybrid.vector_engine import VectorEngine
from search_platform.indexing.document import identity
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.candidates import complete_shards, freeze_time
from search_platform.search.profile import compile_query, invalid


@dataclass(frozen=True)
class ANNCandidate:
    item_id: str
    incarnation: UUID
    projection_revision: int
    projection_hash: str
    input_sha256: str
    source_id: str
    engine_score: float


def query(
    target: VectorTarget,
    request: ProfileSearchRequest,
    vector: list[float],
    space_id: str,
    source_ids: tuple[str, ...],
    now: datetime,
    settings: HybridSettings,
) -> dict[str, Any]:
    if (
        request.cursor
        or request.sort
        or request.facets
        or request.grouping != "none"
        or request.protected_identifiers
    ):
        raise invalid("SEMANTIC_REQUEST_UNSUPPORTED")
    if (
        not source_ids
        or len(source_ids) > 64
        or len(set(source_ids)) != len(source_ids)
        or any(
            not 1 <= len(value) <= 128 or any(ord(char) < 32 for char in value)
            for value in source_ids
        )
    ):
        raise ValueError("supply bounded trusted source scopes")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("ANN filter time must be timezone aware")
    checked = CapturedVector(id="query", input_sha256=target.manifest.space_id, vector=vector)
    if (
        space_id != target.manifest.space_id
        or len(checked.vector) != target.manifest.dimensions
        or not math.isclose(math.hypot(*checked.vector), 1.0, abs_tol=1e-5)
    ):
        raise ValueError("query embedding space or dimensions do not match the generation")
    lexical, _, _ = compile_query(target.artifact, request, target.tenant_id)
    from search_platform.search.catalog_profile import clauses, offer_scope_required

    if (
        request.currency is not None or request.amount_scale is not None
    ) and not offer_scope_required(target.artifact, request):
        if not any(field.path == "offers" for field in target.artifact.index_contract.properties):
            raise invalid("SEMANTIC_REQUEST_UNSUPPORTED")
        _, offer = clauses(target.artifact, request)
        lexical["query"]["bool"]["filter"].append(
            {"nested": {"path": "offers", "query": {"bool": {"filter": offer}}}}
        )
    filters = lexical["query"]["bool"]["filter"] + [
        {"term": {"tenant_id": target.tenant_id}},
        {"term": {"lifecycle": "active"}},
        {"term": {"searchable": True}},
        {"terms": {SOURCE_FIELD: sorted(source_ids)}},
        {"exists": {"field": VECTOR_FIELD}},
    ]
    frozen = freeze_time({"bool": {"filter": filters}}, now.isoformat())
    return {
        "size": settings.search_hybrid_ann_candidates,
        "timeout": f"{settings.search_hybrid_ann_timeout_ms}ms",
        "track_total_hits": False,
        "_source": [
            "tenant_id",
            "item_id",
            "incarnation",
            "projection_revision",
            "projection_hash",
            INPUT_FIELD,
            SOURCE_FIELD,
        ],
        "query": {
            "knn": {
                VECTOR_FIELD: {
                    "vector": checked.vector,
                    "k": settings.search_hybrid_ann_candidates,
                    "filter": frozen,
                }
            }
        },
    }


def candidates(
    adapter: OpenSearch,
    settings: HybridSettings,
    target: VectorTarget,
    physical_uuid: str,
    request: ProfileSearchRequest,
    vector: list[float],
    space_id: str,
    *,
    source_ids: tuple[str, ...],
    now: datetime,
) -> tuple[ANNCandidate, ...]:
    if (
        not settings.search_hybrid_enabled
        or not settings.search_hybrid_vector_enabled
        or request.protected_identifiers
    ):
        return ()
    body = query(target, request, vector, space_id, source_ids, now, settings)
    VectorEngine(adapter).verify(target, physical_uuid)
    response = adapter.request(
        "POST",
        f"/{target.name}/_search",
        json=body,
        params={"allow_partial_search_results": "false"},
        max_response_bytes=settings.search_hybrid_vector_response_bytes,
    )
    if response.status_code != 200:
        raise EngineFailure("VECTOR_SEARCH_FAILED")
    try:
        payload = response.json()
        if (
            not isinstance(payload, dict)
            or payload.get("timed_out") is not False
            or payload.get("terminated_early", False)
        ):
            raise ValueError()
        complete_shards(payload)
        hits = payload["hits"]["hits"]
        if not isinstance(hits, list) or len(hits) > settings.search_hybrid_ann_candidates:
            raise ValueError()
        result = []
        seen: set[str] = set()
        for hit in hits:
            source, score = hit["_source"], hit["_score"]
            item = source["item_id"]
            if (
                set(source) != set(body["_source"])
                or not isinstance(item, str)
                or not item
                or item in seen
                or source["tenant_id"] != target.tenant_id
                or source[SOURCE_FIELD] not in source_ids
                or hit["_index"] != target.name
                or hit["_id"] != identity(target.tenant_id, item)
                or type(score) not in (int, float)
                or not math.isfinite(score)
                or score < 0
                or type(source["projection_revision"]) is not int
                or source["projection_revision"] < 1
                or any(
                    not isinstance(source[key], str)
                    or not re.fullmatch(r"sha256:[0-9a-f]{64}", source[key])
                    for key in ("projection_hash", INPUT_FIELD)
                )
            ):
                raise ValueError()
            result.append(
                ANNCandidate(
                    item,
                    UUID(source["incarnation"]),
                    source["projection_revision"],
                    source["projection_hash"],
                    source[INPUT_FIELD],
                    source[SOURCE_FIELD],
                    float(score),
                )
            )
            seen.add(item)
        return tuple(result)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise EngineFailure("VECTOR_SEARCH_RESPONSE_INVALID") from None
