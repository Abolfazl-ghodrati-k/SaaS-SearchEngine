"""Tenant-bound search over one PostgreSQL-selected concrete generation."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.search import SearchItem, SearchResponse
from search_platform.indexing.document import index_name
from search_platform.indexing.store import lock_resource
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.admission import check_deadline
from search_platform.search.normalization import normalize_query_text
from search_platform.tenancy.authentication import Claims, authenticated_transaction


@dataclass(frozen=True)
class ActiveGeneration:
    generation_id: UUID
    physical_index: str


def resolve_active_generation(engine: Engine, claims: Claims) -> ActiveGeneration | None:
    with authenticated_transaction(engine, claims, compact=True) as (connection, context):
        return _resolve_active_generation(connection, context.tenant_id)


def _resolve_active_generation(connection: Connection, tenant: str) -> ActiveGeneration | None:
    row = (
        connection.execute(
            text("""SELECT generation_id,physical_index FROM platform.search_generation
          WHERE tenant_id=:tenant AND state='active'"""),
            {"tenant": tenant},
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
    engine: Engine | Connection,
    claims: Claims,
    generation: UUID,
    hits: list[dict[str, Any]],
) -> list[SearchItem]:
    with authenticated_transaction(engine, claims, compact=True) as (connection, context):
        return _visible_items(connection, context.tenant_id, generation, hits)


def _matches_candidate(proof: RowMapping | dict[str, Any], hit: dict[str, Any]) -> bool:
    return bool(
        proof["projection_revision"] == hit["projection_revision"]
        and proof["canonical_revision"] == hit["canonical_revision"]
        and str(proof["incarnation"]) == hit["incarnation"]
        and proof["materialization_hash"] == hit["projection_hash"]
        and proof["title"] == hit["title"]
    )


def _visible_items(
    connection: Connection,
    tenant: str,
    generation: UUID,
    hits: list[dict[str, Any]],
) -> list[SearchItem]:
    if not hits:
        return []
    item_ids = [str(hit["item_id"]) for hit in hits]
    statement = text("""SELECT * FROM platform.search_candidate_proofs(
        :tenant,:generation,CAST(:items AS text[]))""")
    evidence = {
        row["item_id"]: row
        for row in connection.execute(
            statement,
            {"tenant": tenant, "generation": generation, "items": item_ids},
        ).mappings()
    }
    results: list[SearchItem] = []
    for hit in hits:
        proof = evidence.get(hit["item_id"])
        if proof is None:
            continue
        if not _matches_candidate(proof, hit):
            continue
        results.append(SearchItem(item_id=hit["item_id"], title=hit["title"]))
    return results


def search(
    engine: Engine | Connection,
    adapter: OpenSearch,
    claims: Claims,
    query: str,
    *,
    after_resolve: Callable[[UUID], None] | None = None,
) -> SearchResponse:
    normalized = normalize_query_text(query)
    if not normalized:
        raise AcceptanceError(400, "INVALID_SEARCH_QUERY", "Search query must not be blank.")
    # Pin one concrete index for the whole request, including a concurrent serving
    # switch. Cleanup takes the exclusive resource lock and waits for pinned reads.
    with authenticated_transaction(engine, claims, compact=True) as (connection, context):
        while True:
            check_deadline()
            generation = _resolve_active_generation(connection, context.tenant_id)
            if generation is None:
                return SearchResponse(items=[])
            lock_resource(connection, generation.generation_id, shared=True)
            active = connection.execute(
                text(
                    "SELECT 1 FROM platform.search_generation WHERE tenant_id=:tenant AND generation_id=:generation AND state='active'"
                ),
                {"tenant": context.tenant_id, "generation": generation.generation_id},
            ).scalar_one_or_none()
            if active:
                break
        if after_resolve:
            after_resolve(generation.generation_id)
        try:
            hits = adapter.lexical_search(generation.generation_id, claims.tenant_id, normalized)
        except EngineFailure as exc:
            raise AcceptanceError(
                503, "SEARCH_UNAVAILABLE", "Search is temporarily unavailable.", retryable=True
            ) from exc
        return SearchResponse(
            items=_visible_items(connection, context.tenant_id, generation.generation_id, hits)
        )
