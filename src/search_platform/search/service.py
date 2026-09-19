"""Tenant-bound search over one PostgreSQL-selected concrete generation."""

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, bindparam, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.search import SearchItem, SearchResponse
from search_platform.indexing.document import index_name
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.tenancy.authentication import Claims, authenticated_transaction


@dataclass(frozen=True)
class ActiveGeneration:
    generation_id: UUID
    physical_index: str


def resolve_active_generation(engine: Engine, claims: Claims) -> ActiveGeneration | None:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT generation_id,physical_index FROM platform.search_generation
                WHERE tenant_id=:tenant AND state='active' AND seeding_complete=true"""),
                {"tenant": context.tenant_id},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    generation = ActiveGeneration(row["generation_id"], row["physical_index"])
    if generation.physical_index != index_name(generation.generation_id):
        raise AcceptanceError(
            503, "SEARCH_UNAVAILABLE", "Search is temporarily unavailable.", retryable=True
        )
    return generation


def visible_items(
    engine: Engine,
    claims: Claims,
    generation: UUID,
    hits: list[dict[str, Any]],
) -> list[SearchItem]:
    if not hits:
        return []
    item_ids = [str(hit["item_id"]) for hit in hits]
    statement = text("""SELECT v.item_id,v.projection_revision,v.canonical_revision,v.incarnation,
        v.materialization_hash FROM platform.visibility_progress v
        JOIN platform.canonical_item c USING (placement_bucket,tenant_id,item_id)
        WHERE v.tenant_id=:tenant AND v.generation_id=:generation AND v.item_id IN :items
          AND c.lifecycle='active' AND c.incarnation=v.incarnation
          AND c.head_revision=v.canonical_revision""").bindparams(
        bindparam("items", expanding=True)
    )
    with authenticated_transaction(engine, claims) as (connection, context):
        evidence = {
            row["item_id"]: row
            for row in connection.execute(
                statement,
                {"tenant": context.tenant_id, "generation": generation, "items": item_ids},
            ).mappings()
        }
    results: list[SearchItem] = []
    for hit in hits:
        proof = evidence.get(hit["item_id"])
        if proof is None:
            continue
        if (
            proof["projection_revision"] != hit["projection_revision"]
            or proof["canonical_revision"] != hit["canonical_revision"]
            or str(proof["incarnation"]) != hit["incarnation"]
            or proof["materialization_hash"] != hit["projection_hash"]
        ):
            continue
        results.append(SearchItem(item_id=hit["item_id"], title=hit["title"]))
    return results


def search(
    engine: Engine,
    adapter: OpenSearch,
    claims: Claims,
    query: str,
    *,
    after_resolve: Callable[[UUID], None] | None = None,
) -> SearchResponse:
    normalized = unicodedata.normalize("NFC", query).strip()
    if not normalized:
        raise AcceptanceError(400, "INVALID_SEARCH_QUERY", "Search query must not be blank.")
    generation = resolve_active_generation(engine, claims)
    if generation is None:
        return SearchResponse(items=[])
    if after_resolve:
        after_resolve(generation.generation_id)
    try:
        hits = adapter.lexical_search(generation.generation_id, claims.tenant_id, normalized)
    except EngineFailure as exc:
        raise AcceptanceError(
            503, "SEARCH_UNAVAILABLE", "Search is temporarily unavailable.", retryable=True
        ) from exc
    return SearchResponse(items=visible_items(engine, claims, generation.generation_id, hits))
