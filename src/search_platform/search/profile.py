"""Execute one verified immutable compiled profile; admit only complete bounded results."""

import base64
import copy
import hashlib
import hmac
import math
import re
import secrets
import unicodedata
from collections import Counter
from collections.abc import Callable
from typing import Any

import httpx
from sqlalchemy import Connection, Engine, text

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.contracts.profile_search import (
    FacetBucket,
    FacetMetadata,
    ProfileSearchRequest,
    ProfileSearchResponse,
)
from search_platform.contracts.search import SearchItem
from search_platform.indexing.document import canonical_json
from search_platform.indexing.store import lock_resource
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.admission import check_deadline
from search_platform.search.service import _visible_items
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def invalid(code: str = "INVALID_SEARCH_REQUEST") -> AcceptanceError:
    return AcceptanceError(400, code, "Search request does not match its compiled profile.")


def compile_query(
    artifact: CompiledLexicalRegistry, request: ProfileSearchRequest, tenant: str
) -> tuple[dict[str, Any], int, str]:
    query = unicodedata.normalize("NFC", request.q).strip()
    if not query:
        raise invalid()
    from search_platform.search.catalog_profile import clauses, offer_scope_required

    root, offer = clauses(artifact, request)
    rich = artifact.index_contract.schema_version.startswith("catalog-index-")
    if (
        request.grouping != "none"
        and artifact.grouping is not None
        and artifact.grouping.mode == "none"
    ):
        raise invalid()
    if request.grouping != "none" and (
        not rich or not any(f.path == "group_id" for f in artifact.registry_fields)
    ):
        raise invalid()
    configured_facets = {field.name for field in artifact.facet_contract}
    if any(name not in configured_facets for name in request.facets):
        raise invalid()
    if offer_scope_required(artifact, request):
        root.append({"nested": {"path": "offers", "query": {"bool": {"filter": offer}}}})
    sorting: list[dict[str, Any]] = [{"_score": "desc"}, {"item_id": "asc"}]
    if request.sort is not None:
        definition = next(
            (field for field in artifact.sort_contract.fields if field.name == request.sort.field),
            None,
        )
        if definition is None or request.sort.direction not in definition.directions:
            raise invalid()
        if definition.path == "item_id":
            sorting = [{"item_id": request.sort.direction}]
        else:
            rule: dict[str, Any] = {"order": request.sort.direction, "missing": "_last"}
            if definition.path.startswith("offers."):
                rule.update(
                    mode="min" if request.sort.direction == "asc" else "max",
                    nested={"path": "offers", "filter": {"bool": {"filter": offer}}},
                )
            if definition.path.startswith("attributes."):
                from search_platform.search.catalog_profile import attribute_selector

                rule.update(
                    mode="min" if request.sort.direction == "asc" else "max",
                    nested={
                        "path": "attributes",
                        "filter": {"bool": {"filter": attribute_selector(definition)}},
                    },
                )
            sorting = [{definition.path: rule}, {"item_id": "asc"}]
    size = request.size or artifact.pagination_contract.default_size
    if size > artifact.pagination_contract.maximum_size:
        raise invalid()
    lexical: list[dict[str, Any]] = [
        {
            field.query_mode: {
                field.path: {
                    "value" if field.query_mode == "term" else "query": query,
                    "boost": field.boost,
                }
            }
        }
        for field in artifact.search_contract.fields
    ]
    lexical = [
        {
            "nested": {
                "path": "offers",
                "score_mode": "max",
                "query": {"bool": {"must": [clause], "filter": offer}},
            }
        }
        if field.path.startswith("offers.")
        else clause
        for field, clause in zip(artifact.search_contract.fields, lexical, strict=True)
    ]
    from search_platform.search.catalog_profile import attribute_selector

    lexical = [
        {
            "nested": {
                "path": "attributes",
                "score_mode": "max",
                "query": {"bool": {"must": [clause], "filter": attribute_selector(field)}},
            }
        }
        if field.path.startswith("attributes.")
        else clause
        for field, clause in zip(artifact.search_contract.fields, lexical, strict=True)
    ]
    mandatory = [
        {
            field.operator: {
                field.path: tenant if field.value == "authenticated_tenant" else field.value
            }
        }
        for field in artifact.search_contract.mandatory_filters
    ]
    body = {
        "query": {
            "bool": {
                "should": lexical,
                "minimum_should_match": 1,
                "filter": mandatory + sorted(root, key=canonical_json),
            }
        },
        "sort": sorting,
    }
    fingerprint = hashlib.sha256(
        canonical_json(
            {
                "body": body,
                "facets": sorted(request.facets),
                "size": size,
                **(
                    {
                        "grouping": request.grouping,
                        "currency": request.currency,
                        "scale": request.amount_scale,
                    }
                    if rich
                    else {}
                ),
            }
        ).encode()
    ).hexdigest()
    return body, size, fingerprint


def _token(nonce: str, position: int, settings: Settings) -> str:
    payload = (
        base64.urlsafe_b64encode(
            base64.urlsafe_b64decode(nonce + "=") + position.to_bytes(2, "big")
        )
        .decode()
        .rstrip("=")
    )
    signature = hmac.new(
        settings.auth_signing_key.get_secret_value().encode(),
        ("profile-search-v1:" + payload).encode(),
        hashlib.sha256,
    ).hexdigest()
    return "v1." + payload + "." + signature


def _decode(token: str, settings: Settings) -> tuple[str, int, str]:
    if re.fullmatch(r"v1\.[A-Za-z0-9_-]{46}\.[0-9a-f]{64}", token) is None:
        raise invalid("INVALID_SEARCH_CURSOR")
    payload = base64.urlsafe_b64decode(token.split(".")[1] + "==")
    nonce = base64.urlsafe_b64encode(payload[:32]).decode().rstrip("=")
    position = int.from_bytes(payload[32:], "big")
    if not 1 <= position <= 999 or not hmac.compare_digest(
        token, _token(nonce, position, settings)
    ):
        raise invalid("INVALID_SEARCH_CURSOR")
    return hashlib.sha256(nonce.encode()).hexdigest(), position, nonce


def _scan(
    adapter: OpenSearch, name: str, body: dict[str, Any], tenant: str, *, rich: bool = False
) -> list[dict[str, Any]]:
    response = adapter.request(
        "POST",
        f"/{name}/_search/point_in_time",
        params={"keep_alive": "120s", "allow_partial_pit_creation": "false"},
    )
    if response.status_code != 200:
        raise EngineFailure("ENGINE_PIT_UNAVAILABLE")
    try:
        payload = response.json()
    except ValueError as exc:
        raise EngineFailure("ENGINE_PIT_INVALID") from exc
    if not isinstance(payload, dict):
        raise EngineFailure("ENGINE_PIT_INVALID")
    pit = payload.get("pit_id")
    if not isinstance(pit, str) or not 1 <= len(pit) <= 16384:
        raise EngineFailure("ENGINE_PIT_INVALID")
    results: list[dict[str, Any]] = []
    after: list[Any] | None = None
    try:
        shards = payload.get("_shards")
        if (
            not isinstance(shards, dict)
            or type(shards.get("failed")) is not int
            or shards["failed"] != 0
            or type(shards.get("total")) is not int
            or shards["total"] < 1
            or type(shards.get("successful")) is not int
            or shards.get("successful") != shards["total"]
        ):
            raise EngineFailure("ENGINE_PIT_INCOMPLETE")
        for _ in range(11):
            check_deadline()
            request = {
                **body,
                "size": 100,
                "pit": {"id": pit},
                "_source": [
                    "tenant_id",
                    "item_id",
                    "incarnation",
                    "canonical_revision",
                    "projection_revision",
                    "projection_hash",
                    "title",
                ],
            }
            if rich:
                from search_platform.catalog.projection import ROOT_TYPES

                request["_source"] += list(ROOT_TYPES) + [
                    "offers",
                    "attributes",
                    "catalog_dependencies",
                ]
            if after is not None:
                request["search_after"] = after
            response = adapter.request("POST", "/_search", json=request)
            if response.status_code != 200:
                raise EngineFailure("ENGINE_SEARCH_FAILED")
            payload = response.json()
            if rich:
                from search_platform.catalog.projection import ROOT_TYPES

                extras = []
                sanitized = copy.deepcopy(payload)
                base = {
                    "tenant_id",
                    "item_id",
                    "incarnation",
                    "canonical_revision",
                    "projection_revision",
                    "projection_hash",
                    "title",
                }
                for raw in sanitized["hits"]["hits"]:
                    source = raw["_source"]
                    if not set(source) <= base | set(ROOT_TYPES) | {
                        "offers",
                        "attributes",
                        "catalog_dependencies",
                    }:
                        raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
                    extras.append({k: v for k, v in source.items() if k not in base})
                    raw["_source"] = {k: v for k, v in source.items() if k in base}
                hits = adapter.parse_search_candidates(
                    httpx.Response(response.status_code, json=sanitized), 100, tenant
                )
                for hit, extra in zip(hits, extras, strict=True):
                    hit.update(extra)
            else:
                hits = adapter.parse_search_candidates(response, 100, tenant)
            shards = payload["_shards"]
            if (
                type(shards.get("total")) is not int
                or shards["total"] < 1
                or type(shards.get("successful")) is not int
                or shards["successful"] != shards["total"]
            ):
                raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")
            raw_hits = payload["hits"]["hits"]
            for hit, raw in zip(hits, raw_hits, strict=True):
                order = raw.get("sort")
                if (
                    not isinstance(order, list)
                    or len(order) != len(body["sort"])
                    or order[-1] != hit["item_id"]
                    or any(
                        value is not None
                        and type(value) not in (str, int, float)
                        or (type(value) is float and not math.isfinite(value))
                        for value in order
                    )
                ):
                    raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
                hit["order"] = order
            if after is not None and hits and hits[-1]["order"] == after:
                raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
            results.extend(hits)
            if len(results) > 1000:
                raise AcceptanceError(
                    429,
                    "SEARCH_ADMISSION_LIMIT",
                    "Exact search exceeds the admitted 1000-candidate bound.",
                )
            if len(hits) < 100:
                break
            after = hits[-1]["order"]
        if len({hit["item_id"] for hit in results}) != len(results):
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
        return results
    finally:
        try:
            adapter.request("DELETE", "/_search/point_in_time", json={"pit_id": [pit]})
        except EngineFailure:
            # The engine's bounded lifetime also reclaims contexts after process death.
            pass


def _verified(
    connection: Connection,
    tenant: str,
    generation: Any,
    hits: list[dict[str, Any]],
    schema: str = "catalog-index-v1",
    grouping: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    accepted: set[str] = set()
    for offset in range(0, len(hits), 100):
        check_deadline()
        accepted.update(
            item.item_id
            for item in _visible_items(connection, tenant, generation, hits[offset : offset + 100])
        )
    from search_platform.indexing.document import catalog_index_fields

    evidence: dict[str, Any] = {}
    rich_hits = [hit for hit in hits if "catalog_dependencies" in hit]
    for offset in range(0, len(rich_hits), 100):
        check_deadline()
        evidence.update(
            {
                row["item_id"]: row
                for row in connection.execute(
                    text(
                        "SELECT * FROM platform.catalog_candidate_payloads(:tenant,CAST(:items AS text[]))"
                    ),
                    {
                        "tenant": tenant,
                        "items": [hit["item_id"] for hit in rich_hits[offset : offset + 100]],
                    },
                ).mappings()
            }
        )
    base = {
        "tenant_id",
        "item_id",
        "incarnation",
        "canonical_revision",
        "projection_revision",
        "projection_hash",
        "title",
        "order",
    }
    results = []
    for hit in hits:
        if hit["item_id"] not in accepted:
            continue
        if "catalog_dependencies" in hit:
            proof = evidence.get(hit["item_id"])
            if proof is None or not proof["dependencies_current"]:
                continue
            expected = catalog_index_fields(
                proof["catalog"], tenant, hit["item_id"], proof["source_id"], schema, grouping
            )
            if {key: value for key, value in hit.items() if key not in base} != expected:
                continue
        results.append(hit)
    return results


def execute(
    engine: Engine | Connection,
    adapter: OpenSearch,
    settings: Settings,
    claims: Claims,
    request: ProfileSearchRequest,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> ProfileSearchResponse:
    session: dict[str, Any] | None = None
    cursor_data = _decode(request.cursor, settings) if request.cursor is not None else None
    with authenticated_transaction(
        engine.execution_options(isolation_level="REPEATABLE READ"), claims, compact=True
    ) as (connection, context):
        generation = (
            connection.execute(
                text(
                    "SELECT *,clock_timestamp()+interval '120 seconds' AS search_cursor_expiry FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
                ),
                {"tenant": context.tenant_id},
            )
            .mappings()
            .one_or_none()
        )
        if generation is None or generation["generation_plan_id"] is None:
            if cursor_data is not None:
                raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Serving generation changed.")
            raise AcceptanceError(
                409,
                "COMPILED_PROFILE_REQUIRED",
                "A managed compiled serving generation is required.",
            )
        lock_resource(connection, generation["generation_id"], shared=True)
        compiled_index_construction._verify_plan_binding(connection, generation)
        artifact = compiled_index_construction._load_artifact(connection, generation)
        position = 0
        nonce = secrets.token_urlsafe(32)
        expiry = generation["search_cursor_expiry"]
        if request.cursor is not None:
            assert cursor_data is not None
            token_hash, position, nonce = cursor_data
            row = (
                connection.execute(
                    text(
                        "SELECT *,expires_at>clock_timestamp() AS live FROM platform.search_cursor WHERE token_hash=:token"
                    ),
                    {"token": token_hash},
                )
                .mappings()
                .one_or_none()
            )
            if (
                row is None
                or row["principal_id"] != claims.sub
                or row["credential_version"] != claims.credential_version
            ):
                raise invalid("INVALID_SEARCH_CURSOR")
            if not row["live"]:
                raise AcceptanceError(410, "SEARCH_CURSOR_EXPIRED", "Search cursor expired.")
            if (
                row["generation_id"] != generation["generation_id"]
                or row["generation_version"] != generation["version"]
                or row["generation_epoch"] != generation["epoch"]
                or row["compiled_semantic_digest"] != generation["compiled_semantic_digest"]
            ):
                raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Serving generation changed.")
            body, size, fingerprint = compile_query(artifact, request, context.tenant_id)
            if row["request_hash"] != fingerprint:
                raise invalid("SEARCH_CURSOR_MISMATCH")
            hits = row["results"]
            if (
                _verified(
                    connection,
                    context.tenant_id,
                    generation["generation_id"],
                    hits,
                    artifact.index_contract.schema_version,
                    artifact.grouping.model_dump(mode="json")
                    if artifact.grouping is not None
                    else None,
                )
                != hits
            ):
                raise AcceptanceError(
                    409, "SEARCH_CURSOR_STALE", "Canonical serving evidence changed."
                )
            expiry = row["expires_at"]
            if position >= len(hits) or position % size:
                raise invalid("INVALID_SEARCH_CURSOR")
        else:
            body, size, fingerprint = compile_query(artifact, request, context.tenant_id)
            try:
                candidates = _scan(
                    adapter,
                    generation["physical_index"],
                    body,
                    context.tenant_id,
                    rich=artifact.index_contract.schema_version.startswith("catalog-index-"),
                )
            except EngineFailure as exc:
                raise AcceptanceError(
                    503, "SEARCH_UNAVAILABLE", "Search is temporarily unavailable.", retryable=True
                ) from exc
            hits = _verified(
                connection,
                context.tenant_id,
                generation["generation_id"],
                candidates,
                artifact.index_contract.schema_version,
                artifact.grouping.model_dump(mode="json")
                if artifact.grouping is not None
                else None,
            )
        from search_platform.search.catalog_profile import (
            offer_scope_required,
            qualifying_offers,
            values,
        )

        now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        eligible_offers = {
            hit["item_id"]: qualifying_offers(hit, artifact, request, now) for hit in hits
        }
        if offer_scope_required(artifact, request) and any(
            not eligible_offers[hit["item_id"]] for hit in hits
        ):
            if request.cursor is not None:
                raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Offer eligibility changed.")
            hits = [hit for hit in hits if eligible_offers[hit["item_id"]]]
        presented = []
        seen_groups: set[str] = set()
        for hit in hits:
            key = (
                hit.get("group_key", hit["item_id"])
                if request.grouping == "canonical_group"
                else hit["item_id"]
            )
            if key not in seen_groups:
                seen_groups.add(key)
                presented.append(hit)
        next_cursor = None
        if position >= len(presented) and position:
            raise invalid("INVALID_SEARCH_CURSOR")
        if position + size < len(presented):
            next_cursor = _token(nonce, position + size, settings)
            if request.cursor is None:
                encoded_hits = canonical_json(hits)
                if (
                    len(encoded_hits.encode()) > 2097152
                    or connection.execute(
                        text("SELECT octet_length(CAST(CAST(:results AS jsonb) AS text))"),
                        {"results": encoded_hits},
                    ).scalar_one()
                    > 2097152
                ):
                    raise AcceptanceError(
                        429, "SEARCH_ADMISSION_LIMIT", "Search snapshot exceeds its byte budget."
                    )
                session = {
                    "bucket": generation["placement_bucket"],
                    "tenant": context.tenant_id,
                    "source": context.source_id,
                    "token": hashlib.sha256(nonce.encode()).hexdigest(),
                    "principal": claims.sub,
                    "credential": claims.credential_version,
                    "generation": generation["generation_id"],
                    "version": generation["version"],
                    "epoch": generation["epoch"],
                    "digest": generation["compiled_semantic_digest"],
                    "request": fingerprint,
                    "results": encoded_hits,
                    "position": size,
                    "expiry": expiry,
                }
        definitions = {f.name: f for f in artifact.facet_contract}
        facet_counts = {
            name: Counter(
                v
                for hit in hits
                for v in values(
                    hit, definitions[name].path, eligible_offers[hit["item_id"]], definitions[name]
                )
            )
            for name in request.facets
        }
        limits = {f.name: f.bucket_limit for f in artifact.facet_contract}
        facets = {
            name: [
                FacetBucket(value=v, count=c)
                for v, c in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[
                    : limits[name]
                ]
            ]
            for name, counts in sorted(facet_counts.items())
        }
        selected = {}
        definition = next(
            (
                f
                for f in artifact.sort_contract.fields
                if request.sort is not None and f.name == request.sort.field
            ),
            None,
        )
        for hit in presented[position : position + size]:
            offers = eligible_offers[hit["item_id"]]
            if offers:
                offers = sorted(offers, key=lambda o: o["offer_id"])
                if definition is not None and definition.path.startswith("offers."):
                    assert request.sort is not None
                    key = definition.path[7:]
                    present = [o for o in offers if o.get(key) is not None]
                    if present:
                        boundary = (min if request.sort.direction == "asc" else max)(
                            value
                            for o in present
                            for value in (o[key] if isinstance(o[key], list) else [o[key]])
                        )
                        offers = [
                            o
                            for o in present
                            if boundary in (o[key] if isinstance(o[key], list) else [o[key]])
                        ]
                selected[hit["item_id"]] = offers[0]["offer_id"]
        result = ProfileSearchResponse(
            items=[
                SearchItem(item_id=hit["item_id"], title=hit["title"])
                for hit in presented[position : position + size]
            ],
            item_total=len(hits),
            group_total=len(presented) if request.grouping == "canonical_group" else None,
            selected_offers=selected,
            facets=facets,
            facet_metadata={
                name: FacetMetadata(complete=len(facet_counts[name]) <= limits[name])
                for name in sorted(request.facets)
            },
            next_cursor=next_cursor,
            compiled_semantic_digest=generation["compiled_semantic_digest"],
            generation_id=str(generation["generation_id"]),
        )
    if session is not None:
        with authenticated_transaction(engine, claims, compact=True) as (connection, _):
            lock_resource(connection, session["generation"], shared=True)
            if not connection.execute(
                text("""SELECT 1 FROM platform.search_generation WHERE tenant_id=:tenant
              AND generation_id=:generation AND version=:version AND epoch=:epoch AND state='active'"""),
                session,
            ).scalar_one_or_none():
                raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Serving generation changed.")
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                {"key": "search-cursor:" + session["tenant"] + ":" + session["source"]},
            )
            connection.execute(
                text("DELETE FROM platform.search_cursor WHERE expires_at<=clock_timestamp()")
            )
            count = connection.execute(
                text(
                    "SELECT count(*) FROM platform.search_cursor WHERE expires_at>clock_timestamp()"
                )
            ).scalar_one()
            if count >= settings.search_cursor_limit:
                raise AcceptanceError(429, "SEARCH_CURSOR_LIMIT", "Too many active source cursors.")
            if not connection.execute(
                text("SELECT :expiry>clock_timestamp()"), session
            ).scalar_one():
                raise AcceptanceError(429, "SEARCH_DEADLINE", "Search snapshot deadline exceeded.")
            connection.execute(
                text("""INSERT INTO platform.search_cursor
              (placement_bucket,tenant_id,source_id,token_hash,principal_id,credential_version,
               generation_id,generation_version,generation_epoch,compiled_semantic_digest,
               request_hash,results,position,expires_at)
              VALUES (:bucket,:tenant,:source,:token,:principal,:credential,:generation,:version,:epoch,
                      :digest,:request,CAST(:results AS jsonb),:position,:expiry)"""),
                session,
            )
            if checkpoint:
                checkpoint("before_session_commit")
    if checkpoint:
        checkpoint("after_session_commit")
    return result
