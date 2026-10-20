"""Experimental snapshot-relative serving; PostgreSQL contains control metadata only.

No canonical candidates, result snapshots, or product bodies are read here.
PITs have a fixed <=120 second ownership lifetime; boundaries are <=100000 pages.
"""

import hashlib
import hmac
import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

from pydantic import TypeAdapter, ValidationError
from pydantic_core import from_json
from sqlalchemy import Engine, text

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.lexical_registry_compilation_store import (
    _response,
    verify_registry_row,
)
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import (
    FacetBucket,
    FacetMetadata,
    ProfileSearchRequest,
    ProfileSearchResponse,
)
from search_platform.contracts.search import SearchItem, SearchResponse
from search_platform.indexing.document import canonical_json, index_name
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.infrastructure.performance import current
from search_platform.search.admission import check_deadline, execution_deadline
from search_platform.search.candidates import complete_shards, freeze_time, order_before
from search_platform.search.catalog_profile import attribute_selector, clauses, qualifying_offers
from search_platform.search.profile import _parse_page, compile_query, invalid
from search_platform.search.scalable import selected_offer
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def token(nonce: str, page: int, settings: Settings) -> str:
    payload = f"v3.{nonce}.{page}"
    signature = hmac.new(
        settings.auth_signing_key.get_secret_value().encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    return payload + "." + signature


def decode(value: str, settings: Settings) -> tuple[str, int, str]:
    match = re.fullmatch(r"v3\.([A-Za-z0-9_-]{22})\.([1-9][0-9]{0,5})\.([0-9a-f]{64})", value)
    if match is None:
        raise invalid("INVALID_SEARCH_CURSOR")
    nonce, page = match[1], int(match[2])
    if page > 100000 or not hmac.compare_digest(value, token(nonce, page, settings)):
        raise invalid("INVALID_SEARCH_CURSOR")
    return hashlib.sha256(nonce.encode()).hexdigest(), page, nonce


@contextmanager
def _budget(engine: Engine, claims: Claims) -> Iterator[dict[str, Any]]:
    # Acquisition and ordinary release use the initial/final authenticated
    # control transactions. Failure cleanup needs its own transaction only when
    # the final transaction did not commit. No connection crosses engine I/O.
    state: dict[str, Any] = {"lease": None, "released": False}
    try:
        yield state
        check_deadline()
    finally:
        if state["lease"] is not None and not state["released"]:
            try:
                with authenticated_transaction(engine, claims, compact=True) as (connection, _):
                    connection.execute(
                        text("SELECT platform.release_search_budget(CAST(:lease AS uuid))"),
                        {"lease": state["lease"]},
                    )
            except AcceptanceError:
                pass


def _control(
    connection: Any, claims: Claims, *, metadata: bool = False
) -> tuple[dict[str, Any] | None, list[str], Any, bool | None]:
    # Authentication has already established SET LOCAL context in a separate
    # statement. One RLS-governed snapshot reads mutable authority at each of
    # the two temporal boundaries; no GUC-setting CTE or authority cache.
    artifact_columns = (
        ", to_jsonb(p) AS plan_row, to_jsonb(c) AS compilation_row, to_jsonb(r) AS registry_row"
        if metadata
        else ""
    )
    artifact_joins = (
        """LEFT JOIN platform.generation_plan p
          ON p.tenant_id=g.tenant_id AND p.plan_id=g.generation_plan_id
          LEFT JOIN platform.lexical_registry_compilation c
          ON c.tenant_id=g.tenant_id AND c.compilation_id=g.compilation_id
          LEFT JOIN platform.lexical_registry_revision r
          ON r.tenant_id=c.tenant_id AND r.registry_id=c.registry_id
          AND r.revision=c.registry_revision AND r.semantic_digest=c.registry_semantic_digest"""
        if metadata
        else ""
    )
    row = (
        connection.execute(
            text(
                """SELECT g.*, security.suppressed_items, policy.admitted,
          clock_timestamp() AS authority_now"""
                + artifact_columns
                + """

          FROM (SELECT 1) anchor
          LEFT JOIN platform.search_generation g
            ON g.tenant_id=:tenant AND g.state='active'
          LEFT JOIN platform.indexed_search_security security ON security.tenant_id=:tenant
          LEFT JOIN platform.source_search_policy policy
            ON policy.tenant_id=:tenant AND policy.source_id=:source """
                + artifact_joins
            ),
            {"tenant": claims.tenant_id, "source": claims.source_id},
        )
        .mappings()
        .one()
    )
    generation = dict(row) if row["generation_id"] is not None else None
    return (
        generation,
        sorted(set(row["suppressed_items"] or [])),
        row["authority_now"],
        row["admitted"],
    )


def _authority(
    connection: Any, claims: Claims, *, metadata: bool = False
) -> tuple[dict[str, Any], list[str]]:
    generation, suppressed, _, admitted = _control(connection, claims, metadata=metadata)
    if generation is None or generation["generation_plan_id"] is None:
        raise AcceptanceError(
            409, "COMPILED_PROFILE_REQUIRED", "A managed compiled serving generation is required."
        )
    if generation["physical_index"] != index_name(generation["generation_id"]):
        raise EngineFailure("ENGINE_GENERATION_IDENTITY_INVALID")
    if generation["admitted"] is False:
        raise AcceptanceError(
            403, "TRAFFIC_NOT_ADMITTED", "This source is outside the admitted serving rollout."
        )
    return generation, suppressed


def _binding(generation: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(
        generation[key] for key in ("generation_id", "version", "epoch", "compiled_semantic_digest")
    )


def _json(adapter: OpenSearch, settings: Settings, body: dict[str, Any]) -> dict[str, Any]:
    check_deadline()
    response = adapter.request(
        "POST",
        "/_search",
        json=body,
        params={"allow_partial_search_results": "false"},
        max_response_bytes=min(settings.search_batch_bytes, settings.search_memory_bytes // 64),
    )
    if response.status_code != 200:
        raise EngineFailure("ENGINE_SEARCH_FAILED")
    try:
        payload = from_json(response.content, allow_inf_nan=False)
    except ValueError as exc:
        raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID") from exc
    if not isinstance(payload, dict) or payload.get("timed_out") is not False:
        raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")
    complete_shards(payload)
    return payload


def _close(adapter: OpenSearch, pit: str) -> None:
    try:
        adapter.request("DELETE", "/_search/point_in_time", json={"pit_id": [pit]})
    except EngineFailure:
        pass


def facet_aggregation(
    definition: Any, offer: list[dict[str, Any]], after: Any = None
) -> dict[str, Any]:
    composite: dict[str, Any] = {
        "size": 250,
        "sources": [{"value": {"terms": {"field": definition.path}}}],
    }
    if after is not None:
        composite["after"] = after
    buckets: dict[str, Any] = {"composite": composite}
    if definition.path.startswith(("offers.", "attributes.")):
        buckets["aggs"] = {"items": {"reverse_nested": {}}}
        path = definition.path.split(".")[0]
        predicates = offer if path == "offers" else attribute_selector(definition)
        return {
            "nested": {"path": path},
            "aggs": {
                "eligible": {
                    "filter": {"bool": {"filter": predicates}},
                    "aggs": {"values": buckets},
                }
            },
        }
    return {"aggs": {"values": buckets}, "filter": {"match_all": {}}}


def _facets(
    adapter: OpenSearch,
    settings: Settings,
    artifact: Any,
    request: ProfileSearchRequest,
    body: dict[str, Any],
    pit: str,
    timestamp: str,
) -> tuple[dict[str, list[FacetBucket]], dict[str, FacetMetadata]]:
    facets: dict[str, list[FacetBucket]] = {}
    metadata: dict[str, FacetMetadata] = {}
    _, offer = clauses(artifact, request)
    offer = freeze_time(offer, timestamp)
    definitions = {value.name: value for value in artifact.facet_contract}
    consumed = 0
    names = sorted(request.facets)
    all_counts: dict[str, dict[str, int]] = {name: {} for name in names}
    boundaries: dict[str, Any] = {name: None for name in names}
    pages = dict.fromkeys(names, 0)
    pending = list(names)
    while pending:
        # The byte cap remains unchanged. Limit independent aggregations per
        # response rather than making one unbounded all-facets allocation.
        for offset in range(0, len(pending), 4):
            batch = pending[offset : offset + 4]
            labels = {
                name: "facet" if len(batch) == 1 else f"facet_{slot}"
                for slot, name in enumerate(batch)
            }
            payload = _json(
                adapter,
                settings,
                {
                    "query": body["query"],
                    "pit": {"id": pit},
                    "size": 0,
                    "aggs": {
                        labels[name]: facet_aggregation(definitions[name], offer, boundaries[name])
                        for name in batch
                    },
                },
            )
            for name in batch:
                definition = definitions[name]
                counts = all_counts[name]
                after = boundaries[name]
                pages[name] += 1
                try:
                    container = payload["aggregations"][labels[name]]
                    if definition.path.startswith(("offers.", "attributes.")):
                        container = container["eligible"]
                    values = container["values"]
                    buckets = values["buckets"]
                    if not isinstance(buckets, list) or len(buckets) > 250:
                        raise ValueError
                    for bucket in buckets:
                        raw = bucket["key"]["value"]
                        value = str(raw).lower() if isinstance(raw, bool) else str(raw)
                        count = (
                            bucket["items"]["doc_count"]
                            if definition.path.startswith(("offers.", "attributes."))
                            else bucket["doc_count"]
                        )
                        if type(count) is not int or count < 0 or value in counts:
                            raise ValueError
                        counts[value] = count
                        consumed += len(value.encode()) + 128
                    next_after = values.get("after_key")
                    if next_after is not None and (
                        not isinstance(next_after, dict) or next_after == after
                    ):
                        raise ValueError
                except (KeyError, TypeError, ValueError) as exc:
                    raise EngineFailure("ENGINE_AGGREGATION_INVALID") from exc
                if consumed > settings.search_aggregate_bytes or len(counts) > 10000:
                    raise AcceptanceError(
                        429,
                        "SEARCH_AGGREGATION_LIMIT",
                        "Exact facet enumeration exceeds its resource budget.",
                    )
                if not buckets or next_after is None:
                    boundaries.pop(name)
                elif pages[name] >= 41:
                    raise AcceptanceError(
                        429,
                        "SEARCH_AGGREGATION_LIMIT",
                        "Exact facet enumeration exceeds its bucket budget.",
                    )
                else:
                    boundaries[name] = next_after
        pending = [name for name in names if name in boundaries]
    for name in names:
        definition = definitions[name]
        counts = all_counts[name]
        facets[name] = [
            FacetBucket(value=value, count=count)
            for value, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[
                : definition.bucket_limit
            ]
        ]
        metadata[name] = FacetMetadata(
            scope="indexed_pit_matches", complete=len(counts) <= definition.bucket_limit
        )
    return facets, metadata


# The durable object contains only the bounded public facet response, not hits
# or the catalog. Its enclosing immutable session supplies all authority,
# fingerprint, PIT and expiry bindings. Legacy/oversize sessions recompute.
_FACET_VALUES = TypeAdapter(dict[str, list[FacetBucket]])
_FACET_METADATA = TypeAdapter(dict[str, FacetMetadata])


def _facet_snapshot(
    facets: dict[str, list[FacetBucket]],
    metadata: dict[str, FacetMetadata],
    settings: Settings,
) -> dict[str, Any] | None:
    if not facets:
        return None
    limit = min(65536, settings.search_aggregate_bytes) // 2
    # Reject before model_dump/JSON allocation. Six bytes per code point bounds
    # JSON escapes and UTF-8; constants cover both keys and fixed metadata.
    # Oversize public responses still work, but do not allocate a cache copy.
    estimated = 64
    for name, buckets in facets.items():
        estimated += 12 * len(name) + 256
        for bucket in buckets:
            estimated += 6 * len(bucket.value) + len(str(bucket.count)) + 32
            if estimated > limit:
                return None
        if estimated > limit:
            return None
    value = {
        "values": {
            name: [bucket.model_dump() for bucket in buckets] for name, buckets in facets.items()
        },
        "metadata": {name: entry.model_dump() for name, entry in metadata.items()},
    }
    # Conservative room for PostgreSQL jsonb's whitespace representation.
    if len(canonical_json(value).encode()) * 2 > min(65536, settings.search_aggregate_bytes):
        return None
    return value


def _restore_facets(
    value: Any, request: ProfileSearchRequest, settings: Settings
) -> tuple[dict[str, list[FacetBucket]], dict[str, FacetMetadata]]:
    try:
        if not isinstance(value, dict) or set(value) != {"values", "metadata"}:
            raise ValueError
        if len(canonical_json(value).encode()) * 2 > min(65536, settings.search_aggregate_bytes):
            raise ValueError
        facets = _FACET_VALUES.validate_python(value["values"], strict=True)
        metadata = _FACET_METADATA.validate_python(value["metadata"], strict=True)
        if set(facets) != set(request.facets) or set(metadata) != set(request.facets):
            raise ValueError
        if any(bucket.count < 0 for buckets in facets.values() for bucket in buckets):
            raise ValueError
        if any(entry.scope != "indexed_pit_matches" for entry in metadata.values()):
            raise ValueError
        return facets, metadata
    except (ValueError, TypeError, ValidationError) as exc:
        raise EngineFailure("ENGINE_CURSOR_FACETS_INVALID") from exc


def _group_budget(groups: list[str], settings: Settings) -> None:
    # These are indexed group keys, never product proofs or full result payloads.
    if len(groups) > 100000 or sum(len(key.encode()) + 8 for key in groups) > min(
        settings.search_aggregate_bytes, settings.search_batch_bytes
    ):
        raise AcceptanceError(
            429,
            "SEARCH_GROUP_LIMIT",
            "Exact grouped continuation exceeds its group or query byte budget.",
        )


def _group_totals(
    adapter: OpenSearch, settings: Settings, body: dict[str, Any], pit: str
) -> tuple[int, int]:
    """Enumerate engine group buckets once, retaining only scalar counts and a boundary."""
    after = None
    groups = documents = 0
    total: int | None = None
    for _ in range(101):
        composite: dict[str, Any] = {
            "size": 1000,
            "sources": [{"group": {"terms": {"field": "group_key"}}}],
        }
        if after is not None:
            composite["after"] = after
        payload = _json(
            adapter,
            settings,
            {
                "query": body["query"],
                "pit": {"id": pit},
                "size": 0,
                "track_total_hits": True,
                "aggs": {
                    "groups": {"composite": composite},
                    "missing_group": {"missing": {"field": "group_key"}},
                },
            },
        )
        try:
            count = payload["hits"]["total"]
            if count["relation"] != "eq" or type(count["value"]) is not int or count["value"] < 0:
                raise ValueError
            if total is not None and total != count["value"]:
                raise ValueError
            total = count["value"]
            if payload["aggregations"]["missing_group"]["doc_count"] != 0:
                raise ValueError
            values = payload["aggregations"]["groups"]
            buckets = values["buckets"]
            if not isinstance(buckets, list) or len(buckets) > 1000:
                raise ValueError
            previous = after["group"] if after is not None else None
            for bucket in buckets:
                key, amount = bucket["key"]["group"], bucket["doc_count"]
                if (
                    not isinstance(key, str)
                    or not 1 <= len(key) <= 256
                    or type(amount) is not int
                    or amount < 1
                ):
                    raise ValueError
                if previous is not None and key <= previous:
                    raise ValueError
                previous = key
                documents += amount
            groups += len(buckets)
            next_after = values.get("after_key")
            if next_after is not None and (
                not isinstance(next_after, dict)
                or set(next_after) != {"group"}
                or not isinstance(next_after["group"], str)
                or previous is None
                or next_after["group"] < previous
                or after is not None
                and next_after["group"] <= after["group"]
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError) as exc:
            raise EngineFailure("ENGINE_GROUP_AGGREGATION_INVALID") from exc
        if groups > 100000:
            raise AcceptanceError(
                429, "SEARCH_GROUP_LIMIT", "Exact group count exceeds its 100000 bucket budget."
            )
        if not buckets or next_after is None:
            if documents != total:
                raise EngineFailure("ENGINE_GROUP_AGGREGATION_INCOMPLETE")
            return total, groups
        after = next_after
    raise AcceptanceError(
        429, "SEARCH_GROUP_LIMIT", "Exact group count exceeds its aggregation budget."
    )


def _group_page(
    adapter: OpenSearch,
    settings: Settings,
    query: dict[str, Any],
    body: dict[str, Any],
    tenant: str,
    size: int,
    after: Any,
    previous_groups: list[str],
) -> list[dict[str, Any]]:
    """Return first-ranked representatives without rescanning already emitted groups."""
    excluded = list(previous_groups)
    _group_budget(excluded, settings)
    seen = set(excluded)
    presented: list[dict[str, Any]] = []
    boundary = after
    # Every nonempty round adds a new group; at most size+1 rounds can be needed.
    for _ in range(size + 1):
        filters = list(body["query"]["bool"].get("must_not", []))
        if excluded:
            filters.append({"terms": {"group_key": list(excluded)}})
        request = {
            **query,
            "query": {"bool": {**body["query"]["bool"], "must_not": filters}},
            "size": size + 1,
            "track_total_hits": False,
        }
        if boundary is not None:
            request["search_after"] = boundary
        payload = _json(adapter, settings, request)
        hits = _parse_page(adapter, payload, body, tenant, size + 1, rich=True)
        for hit in hits:
            if boundary is not None and not order_before(boundary, hit["order"], body["sort"]):
                raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
            boundary = hit["order"]
            key = hit.get("group_key")
            if not isinstance(key, str) or not 1 <= len(key) <= 256:
                raise EngineFailure("ENGINE_GROUP_IDENTITY_INVALID")
            if key not in seen:
                seen.add(key)
                excluded.append(key)
                presented.append(hit)
                _group_budget(excluded, settings)
                if len(presented) == size + 1:
                    return presented
        if len(hits) < size + 1:
            return presented
        if not hits:
            return presented
    raise EngineFailure("ENGINE_GROUP_PAGE_INCOMPLETE")


def release(
    engine: Engine, adapter: OpenSearch, settings: Settings, claims: Claims, cursor: str
) -> None:
    token_hash, _, _ = decode(cursor, settings)
    with authenticated_transaction(engine, claims, compact=True) as (connection, _):
        pit = connection.execute(
            text(
                "DELETE FROM platform.indexed_search_session WHERE token_hash=:token RETURNING pit_id"
            ),
            {"token": token_hash},
        ).scalar_one_or_none()
    if pit is not None:
        _close(adapter, pit)


def run(
    engine: Engine,
    adapter: OpenSearch,
    settings: Settings,
    claims: Claims,
    request: ProfileSearchRequest,
) -> ProfileSearchResponse:
    pit: str | None = None
    retained = request.cursor is not None
    nonce = secrets.token_urlsafe(16)
    token_hash = hashlib.sha256(nonce.encode()).hexdigest()
    page = 0
    after = None
    previous_groups: list[str] = []
    saved_facets: Any = None
    group_total: int | None = None
    item_total: int | None = None
    grouped = request.grouping == "canonical_group"
    if request.cursor:
        token_hash, page, nonce = decode(request.cursor, settings)
    try:
        with (
            execution_deadline(settings.search_execution_seconds),
            _budget(engine, claims) as budget,
        ):
            with authenticated_transaction(engine, claims, compact=True) as (connection, _):
                generation, suppressed = _authority(connection, claims, metadata=True)
                compiled_index_construction.verify_plan_binding(generation, generation["plan_row"])
                compilation = generation["compilation_row"]
                if compilation is None:
                    raise AcceptanceError(
                        404, "COMPILATION_NOT_FOUND", "Compilation was not found."
                    )
                verify_registry_row(compilation, generation["registry_row"])
                artifact = compiled_index_construction.verify_artifact_binding(
                    generation, compilation, _response(compilation).compiled_artifact
                )
                body, size, fingerprint = compile_query(artifact, request, claims.tenant_id)
                now = generation["authority_now"]
                expiry = now + timedelta(seconds=min(120, settings.search_cursor_seconds))
                if request.cursor:
                    row = (
                        connection.execute(
                            text(
                                """SELECT s.*,s.expires_at>clock_timestamp() AS live,
                            (SELECT boundary FROM platform.indexed_search_boundary b
                              WHERE b.token_hash=s.token_hash AND b.page=:page) AS boundary
                            FROM platform.indexed_search_session s WHERE s.token_hash=:token"""
                            ),
                            {"token": token_hash, "page": page},
                        )
                        .mappings()
                        .one_or_none()
                    )
                    if row is None:
                        raise invalid("INVALID_SEARCH_CURSOR")
                    if not row["live"]:
                        raise AcceptanceError(
                            410, "SEARCH_CURSOR_EXPIRED", "Search cursor expired."
                        )
                    if (
                        row["generation_id"],
                        row["generation_version"],
                        row["generation_epoch"],
                        row["compiled_semantic_digest"],
                    ) != _binding(generation) or row["security_hash"] != _digest(suppressed):
                        raise AcceptanceError(
                            409, "SEARCH_CURSOR_STALE", "Serving authority changed."
                        )
                    if row["request_hash"] != fingerprint:
                        raise invalid("SEARCH_CURSOR_MISMATCH")
                    pit, now, expiry = row["pit_id"], row["frozen_at"], row["expires_at"]
                    saved_facets = row["facet_snapshot"]
                    after = row["boundary"]
                    if after is None:
                        raise invalid("INVALID_SEARCH_CURSOR")
                    if grouped:
                        group_total, item_total = (
                            row["indexed_group_total"],
                            row["indexed_item_total"],
                        )
                        if group_total is None or item_total is None:
                            raise invalid("INVALID_SEARCH_CURSOR")
                        previous_groups = list(
                            connection.execute(
                                text(
                                    "SELECT group_key FROM platform.indexed_search_group WHERE token_hash=:token AND page<:page ORDER BY page,slot"
                                ),
                                {"token": token_hash, "page": page},
                            ).scalars()
                        )
                        _group_budget(previous_groups, settings)
                # Keep the shared admission-policy row lock out of plan,
                # compilation and cursor work; reserve only before engine I/O.
                budget["lease"] = connection.execute(
                    text("SELECT platform.acquire_search_budget()")
                ).scalar_one()
                if budget["lease"] is None:
                    raise AcceptanceError(
                        429,
                        "SEARCH_RATE_OR_CONCURRENCY_LIMIT",
                        "Search admission budget is exhausted.",
                        retryable=True,
                    )
            body = freeze_time(body, now.isoformat())
            if suppressed:
                body["query"]["bool"].setdefault("must_not", []).append(
                    {"terms": {"item_id": suppressed}}
                )
            if pit is None:
                response = adapter.request(
                    "POST",
                    f"/{generation['physical_index']}/_search/point_in_time",
                    params={
                        "keep_alive": f"{min(120, settings.search_cursor_seconds)}s",
                        "allow_partial_pit_creation": "false",
                    },
                    max_response_bytes=32768,
                )
                if response.status_code != 200:
                    raise EngineFailure("ENGINE_PIT_UNAVAILABLE")
                payload = response.json()
                if (
                    not isinstance(payload, dict)
                    or not isinstance(payload.get("pit_id"), str)
                    or not 1 <= len(payload["pit_id"]) <= 16384
                ):
                    raise EngineFailure("ENGINE_PIT_INVALID")
                pit = payload["pit_id"]
                complete_shards(payload)
            fields = [
                "tenant_id",
                "item_id",
                "incarnation",
                "canonical_revision",
                "projection_revision",
                "projection_hash",
                "title",
            ]
            rich = artifact.index_contract.schema_version.startswith("catalog-index-")
            if rich:
                from search_platform.catalog.projection import ROOT_TYPES

                fields += list(ROOT_TYPES) + ["offers", "attributes", "catalog_dependencies"]
            query = {
                **body,
                "size": size + 1,
                "pit": {"id": pit},
                "_source": fields,
                "track_total_hits": True,
            }
            if after is not None:
                query["search_after"] = after
            total: dict[str, Any]
            if grouped:
                if group_total is None:
                    item_total, group_total = _group_totals(adapter, settings, body, pit)
                hits = _group_page(
                    adapter, settings, query, body, claims.tenant_id, size, after, previous_groups
                )
                total = {"value": item_total}
            else:
                payload = _json(adapter, settings, query)
                hits = _parse_page(adapter, payload, body, claims.tenant_id, size + 1, rich=rich)
                previous = after
                for hit in hits:
                    if previous is not None and not order_before(
                        previous, hit["order"], body["sort"]
                    ):
                        raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
                    previous = hit["order"]
                total = payload["hits"].get("total")
                if (
                    not isinstance(total, dict)
                    or total.get("relation") != "eq"
                    or type(total.get("value")) is not int
                    or total["value"] < len(hits)
                ):
                    raise EngineFailure("ENGINE_TOTAL_INEXACT")
            if saved_facets is None:
                facets, metadata = _facets(
                    adapter, settings, artifact, request, body, pit, now.isoformat()
                )
            else:
                facets, metadata = _restore_facets(saved_facets, request, settings)
            more = len(hits) > size
            if more and page >= 100000:
                raise AcceptanceError(
                    429,
                    "SEARCH_CURSOR_PAGE_LIMIT",
                    "Indexed pagination exceeds its boundary budget.",
                )
            selected: dict[str, str] = {}
            definition = next(
                (
                    value
                    for value in artifact.sort_contract.fields
                    if request.sort and value.name == request.sort.field
                ),
                None,
            )
            for hit in hits[:size]:
                chosen = selected_offer(
                    hit, qualifying_offers(hit, artifact, request, now), definition, request
                )
                if chosen is not None:
                    selected[hit["item_id"]] = chosen
            with authenticated_transaction(engine, claims, compact=True) as (connection, _):
                final_generation, final_suppressed = _authority(connection, claims)
                if (
                    _binding(final_generation) != _binding(generation)
                    or final_suppressed != suppressed
                ):
                    raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Serving authority changed.")
                if final_generation["authority_now"] >= expiry:
                    raise AcceptanceError(410, "SEARCH_CURSOR_EXPIRED", "Search cursor expired.")
                if more:
                    session = None
                    if not retained:
                        session = {
                            "generation": str(generation["generation_id"]),
                            "version": generation["version"],
                            "epoch": generation["epoch"],
                            "digest": generation["compiled_semantic_digest"],
                            "request": fingerprint,
                            "security": _digest(suppressed),
                            "pit": pit,
                            "now": now.isoformat(),
                            "expiry": expiry.isoformat(),
                            "item_total": item_total,
                            "group_total": group_total,
                            "facets": _facet_snapshot(facets, metadata, settings),
                        }
                    result = connection.execute(
                        text("""SELECT platform.persist_indexed_cursor(
                          :token,:page,CAST(:boundary AS jsonb),CAST(:groups AS jsonb),
                          CAST(:session AS jsonb),:limit)"""),
                        {
                            "token": token_hash,
                            "page": page,
                            "boundary": canonical_json(hits[size - 1]["order"]),
                            "groups": canonical_json([hit["group_key"] for hit in hits[:size]])
                            if grouped
                            else None,
                            "session": canonical_json(session) if session is not None else None,
                            "limit": settings.search_cursor_limit,
                        },
                    ).scalar_one()
                    if result == "limit":
                        raise AcceptanceError(
                            429, "SEARCH_CURSOR_LIMIT", "Too many active source cursors."
                        )
                    if result != "ok":
                        raise EngineFailure(
                            "ENGINE_GROUP_REPLAY_CONFLICT"
                            if result == "group_conflict"
                            else "ENGINE_CURSOR_BOUNDARY_CONFLICT"
                        )
                connection.execute(
                    text("SELECT platform.release_search_budget(CAST(:lease AS uuid))"),
                    {"lease": budget["lease"]},
                )
            # Mark only after the authenticated transaction commit succeeded.
            # A rollback/lost commit acknowledgement still invokes idempotent
            # fallback cleanup, without bypassing credential checks.
            budget["released"] = True
            retained = retained or more
            phases = current.get()
            if phases is not None:
                phases.update(
                    indexed_serving=1,
                    canonical_candidate_verifications=0,
                    canonical_product_reconstructions=0,
                    canonical_facet_queries=0,
                    full_match_cursor_reconstructions=0,
                )
            return ProfileSearchResponse(
                items=[
                    SearchItem(item_id=hit["item_id"], title=hit["title"]) for hit in hits[:size]
                ],
                item_total=total["value"],
                group_total=group_total,
                total_scope="indexed_pit_matches",
                selected_offers=selected,
                facets=facets,
                facet_metadata=metadata,
                next_cursor=token(nonce, page + 1, settings) if more else None,
                compiled_semantic_digest=generation["compiled_semantic_digest"],
                generation_id=str(generation["generation_id"]),
            )
    except EngineFailure as exc:
        raise AcceptanceError(
            503, "SEARCH_UNAVAILABLE", "Search is temporarily unavailable.", retryable=True
        ) from exc
    finally:
        if pit is not None and not retained:
            _close(adapter, pit)


def lexical(
    engine: Engine, adapter: OpenSearch, settings: Settings, claims: Claims, query: str
) -> SearchResponse:
    """Preserve GET's title-only response while serving one scoped engine snapshot."""
    import unicodedata

    normalized = unicodedata.normalize("NFC", query).strip()
    if not normalized:
        raise AcceptanceError(400, "INVALID_SEARCH_QUERY", "Search query must not be blank.")

    def resolve(connection: Any) -> tuple[dict[str, Any] | None, list[str]]:
        generation, suppressed, _, admitted = _control(connection, claims)
        if admitted is False:
            raise AcceptanceError(
                403, "TRAFFIC_NOT_ADMITTED", "This source is outside the admitted serving rollout."
            )
        return generation, suppressed

    try:
        with (
            execution_deadline(settings.search_execution_seconds),
            _budget(engine, claims) as budget,
        ):
            with authenticated_transaction(engine, claims, compact=True) as (connection, _):
                generation, suppressed = resolve(connection)
                budget["lease"] = connection.execute(
                    text("SELECT platform.acquire_search_budget()")
                ).scalar_one()
                if budget["lease"] is None:
                    raise AcceptanceError(
                        429,
                        "SEARCH_RATE_OR_CONCURRENCY_LIMIT",
                        "Search admission budget is exhausted.",
                        retryable=True,
                    )
                if generation is None:
                    connection.execute(
                        text("SELECT platform.release_search_budget(CAST(:lease AS uuid))"),
                        {"lease": budget["lease"]},
                    )
            if generation is None:
                budget["released"] = True
                return SearchResponse(items=[])
            if generation["physical_index"] != index_name(generation["generation_id"]):
                raise EngineFailure("ENGINE_GENERATION_IDENTITY_INVALID")
            response = adapter.request(
                "POST",
                f"/{generation['physical_index']}/_search",
                params={"allow_partial_search_results": "false"},
                max_response_bytes=settings.search_batch_bytes,
                json={
                    "size": 20,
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
                            "must": [{"match": {"title": {"query": normalized}}}],
                            "filter": [
                                {"term": {"tenant_id": claims.tenant_id}},
                                {"term": {"lifecycle": "active"}},
                                {"term": {"searchable": True}},
                            ],
                            "must_not": [{"terms": {"item_id": suppressed}}] if suppressed else [],
                        }
                    },
                    "sort": [{"_score": "desc"}, {"item_id": "asc"}],
                },
            )
            if response.status_code != 200:
                raise EngineFailure("ENGINE_SEARCH_FAILED")
            payload = from_json(response.content, allow_inf_nan=False)
            complete_shards(payload)
            hits = adapter.parse_candidate_payload(payload, 20, claims.tenant_id)
            with authenticated_transaction(engine, claims, compact=True) as (connection, _):
                final_generation, final_suppressed = resolve(connection)
                if (
                    final_generation is None
                    or _binding(final_generation) != _binding(generation)
                    or final_suppressed != suppressed
                ):
                    raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Serving authority changed.")
                connection.execute(
                    text("SELECT platform.release_search_budget(CAST(:lease AS uuid))"),
                    {"lease": budget["lease"]},
                )
            budget["released"] = True
            return SearchResponse(
                items=[SearchItem(item_id=hit["item_id"], title=hit["title"]) for hit in hits]
            )
    except (EngineFailure, ValueError) as exc:
        raise AcceptanceError(
            503, "SEARCH_UNAVAILABLE", "Search is temporarily unavailable.", retryable=True
        ) from exc
