"""Exact optional nested winner retrieval for immutable catalog-index contracts."""

import math
from copy import deepcopy
from typing import Any

from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.catalog_profile import clauses
from search_platform.search.indexed_fields import hit_fields
from search_platform.search.profile import _parse_page


def retrieval(
    artifact: CompiledLexicalRegistry, request: ProfileSearchRequest, body: dict[str, Any]
) -> tuple[dict[str, Any], list[str], int]:
    """Choose from pinned schema before I/O; optional filter never changes root scores."""
    fields = [f for f in hit_fields(artifact, request) if not f.startswith("offers.")]
    if artifact.index_contract.schema_version not in ("catalog-index-v1", "catalog-index-v2"):
        return body, fields, 0
    _, offer = clauses(artifact, request)
    sorting: list[dict[str, Any]] = []
    definition = next(
        (f for f in artifact.sort_contract.fields if request.sort and f.name == request.sort.field),
        None,
    )
    if definition is not None and definition.path.startswith("offers."):
        assert request.sort is not None
        sorting.append(
            {
                definition.path: {
                    "order": request.sort.direction,
                    "mode": "min" if request.sort.direction == "asc" else "max",
                    "missing": "_last",
                }
            }
        )
    sorting.append({"offers.offer_id": "asc"})
    result = deepcopy(body)
    result["query"]["bool"].setdefault("filter", []).append(
        {
            "bool": {
                "must": [{"match_all": {}}],
                "should": [
                    {
                        "nested": {
                            "path": "offers",
                            "score_mode": "none",
                            "query": {"bool": {"filter": offer}},
                            "inner_hits": {
                                "name": "selected_offer",
                                "size": 1,
                                "_source": False,
                                "docvalue_fields": ["offers.offer_id"],
                                "sort": sorting,
                            },
                        }
                    }
                ],
                "minimum_should_match": 0,
            }
        }
    )
    return result, fields, len(sorting)


def parse_page(
    adapter: OpenSearch,
    payload: dict[str, Any],
    body: dict[str, Any],
    tenant: str,
    size: int,
    *,
    winner_sorts: int,
) -> list[dict[str, Any]]:
    """Validate the distinct inner-hit envelope, then unchanged root identity/sort proofs."""
    if not winner_sorts:
        return _parse_page(adapter, payload, body, tenant, size, rich=False)
    try:
        raw_hits = payload["hits"]["hits"]
        if not isinstance(raw_hits, list) or len(raw_hits) > size:
            raise ValueError
        roots = []
        winners = []
        for raw in raw_hits:
            inner = raw["inner_hits"]
            if set(inner) != {"selected_offer"} or set(inner["selected_offer"]) != {"hits"}:
                raise ValueError
            page = inner["selected_offer"]["hits"]
            if set(page) != {"total", "max_score", "hits"} or page["max_score"] is not None:
                raise ValueError
            total = page["total"]
            if (
                set(total) != {"value", "relation"}
                or total["relation"] != "eq"
                or type(total["value"]) is not int
                or not 0 <= total["value"] <= 64
            ):
                raise ValueError
            hits = page["hits"]
            if not isinstance(hits, list) or len(hits) != min(1, total["value"]):
                raise ValueError
            winner = None
            if hits:
                hit = hits[0]
                if set(hit) != {"_index", "_id", "_nested", "_score", "fields", "sort"}:
                    raise ValueError
                if (
                    hit["_index"] != raw["_index"]
                    or hit["_id"] != raw["_id"]
                    or hit["_score"] is not None
                ):
                    raise ValueError
                nested = hit["_nested"]
                if (
                    set(nested) != {"field", "offset"}
                    or nested["field"] != "offers"
                    or type(nested["offset"]) is not int
                    or not 0 <= nested["offset"] < 64
                ):
                    raise ValueError
                fields = hit["fields"]
                if (
                    set(fields) != {"offers.offer_id"}
                    or not isinstance(fields["offers.offer_id"], list)
                    or len(fields["offers.offer_id"]) != 1
                ):
                    raise ValueError
                winner = fields["offers.offer_id"][0]
                if (
                    not isinstance(winner, str)
                    or not 1 <= len(winner) <= 128
                    or any(ord(c) < 32 or ord(c) == 127 for c in winner)
                ):
                    raise ValueError
                order = hit["sort"]
                if (
                    not isinstance(order, list)
                    or len(order) != winner_sorts
                    or order[-1] != winner
                    or any(
                        v is not None
                        and (
                            type(v) not in (str, int, float)
                            or type(v) is float
                            and not math.isfinite(v)
                        )
                        for v in order
                    )
                ):
                    raise ValueError
            source = raw["_source"]
            if not isinstance(source, dict) or not set(source) <= {
                "tenant_id",
                "item_id",
                "incarnation",
                "canonical_revision",
                "projection_revision",
                "projection_hash",
                "title",
                "group_key",
            }:
                raise ValueError
            roots.append({k: v for k, v in raw.items() if k != "inner_hits"})
            winners.append(winner)
        sanitized = {**payload, "hits": {**payload["hits"], "hits": roots}}
        result = _parse_page(adapter, sanitized, body, tenant, size, rich=True)
        for hit, winner in zip(result, winners, strict=True):
            hit["selected_offer_id"] = winner
        return result
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise EngineFailure("ENGINE_SELECTED_OFFER_INVALID") from exc
