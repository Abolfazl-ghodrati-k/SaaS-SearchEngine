"""Accepted-work v4 contextual journeys over immutable policy and engine snapshots."""

import hashlib
import hmac
import json
import logging
import re
import secrets
from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Engine, text

from search_platform.category_intelligence.ranking import (
    CategoryRankingService,
    apply_boost,
    current_path,
    replay_plan,
)
from search_platform.configuration import compiled_index_construction
from search_platform.configuration.contextual_facets import jsonb_bound
from search_platform.configuration.contextual_facets_store import verified
from search_platform.configuration.lexical_registry_compilation_store import (
    _response,
    verify_registry_row,
)
from search_platform.configuration.settings import Settings
from search_platform.contracts.contextual_facets import (
    ContextualCursor,
    ContextualFirst,
    ContextualMoreResponse,
    ContextualSearchResponse,
    SearchExplanation,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json, index_name
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.infrastructure.performance import span, timed
from search_platform.search import explanation_diagnostics, indexed, query_correction
from search_platform.search.admission import execution_deadline
from search_platform.search.candidates import complete_shards, freeze_time, order_before
from search_platform.search.catalog_profile import qualifying_offers
from search_platform.search.category_meanings import MeaningPage
from search_platform.search.contextual_facets import (
    aggregation,
    bound,
    fail,
    limit,
    parse,
    resolve,
    scoped_query,
)
from search_platform.search.indexed_fields import hit_fields
from search_platform.search.normalization import normalize_query_text
from search_platform.search.offer_retrieval import parse_page, retrieval
from search_platform.search.profile import invalid
from search_platform.search.scalable import selected_offer
from search_platform.search.text_matching import expansion as text_expansion
from search_platform.tenancy.authentication import (
    Claims,
    _engine_transaction,
    authenticated_transaction,
)

Purpose = Literal["context", "hits", "facet"]
logger = logging.getLogger(__name__)


def token(nonce: str, purpose: Purpose, page: int, slot: int, settings: Settings) -> str:
    payload = f"v4.{purpose}.{nonce}.{page}.{slot}"
    signature = hmac.new(
        settings.auth_signing_key.get_secret_value().encode(),
        ("contextual-facets-v1:" + purpose + ":" + payload).encode(),
        hashlib.sha256,
    ).hexdigest()
    return payload + "." + signature


def decode(value: str, purpose: Purpose, settings: Settings) -> tuple[str, str, int, int]:
    match = re.fullmatch(
        r"v4\.(context|hits|facet)\.([A-Za-z0-9_-]{22})\.(0|[1-9][0-9]{0,5})\.([0-3])\.([0-9a-f]{64})",
        value,
    )
    if match is None or match[1] != purpose:
        raise invalid("INVALID_SEARCH_CURSOR")
    nonce, page, slot = match[2], int(match[3]), int(match[4])
    if (
        page > 100000
        or purpose == "facet"
        and not 1 <= page <= 40
        or purpose == "hits"
        and (page == 0 or slot != 0)
        or purpose == "context"
        and (page != 0 or slot != 0)
        or not hmac.compare_digest(value, token(nonce, purpose, page, slot, settings))
    ):
        raise invalid("INVALID_SEARCH_CURSOR")
    return hashlib.sha256(nonce.encode()).hexdigest(), nonce, page, slot


@timed("contextual_serialize")
def serialize(value: dict[str, Any], settings: Settings) -> bytes:
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    maximum = min(settings.search_batch_bytes, settings.search_memory_bytes // 64)
    if len(raw) > maximum:
        raise limit("public", maximum)
    return raw


def state_limit() -> AcceptanceError:
    return AcceptanceError(
        422,
        "SEARCH_FACET_STATE_LIMIT",
        "Facet state limit reached.",
        details={"complete": "false", "completion_reason": "state_limit", "limit": 65536},
    )


@timed("contextual_release")
def release(
    engine: Engine, adapter: OpenSearch, settings: Settings, claims: Claims, value: str
) -> None:
    token_hash, _, _, _ = decode(value, "context", settings)
    with authenticated_transaction(engine, claims, compact=True) as (connection, _):
        pit = connection.execute(
            text(
                "DELETE FROM platform.indexed_search_session WHERE token_hash=:token AND search_contract='contextual-facets-v1' RETURNING pit_id"
            ),
            {"token": token_hash},
        ).scalar_one_or_none()
    if pit is not None:
        indexed._close(adapter, pit)


def discard_undelivered_context(
    engine: Engine, adapter: OpenSearch, settings: Settings, claims: Claims, value: str
) -> None:
    try:
        release(engine, adapter, settings, claims, value)
    except Exception:
        # Expiry still bounds the undelivered context if cleanup cannot authenticate
        # or reach its dependencies. Preserve the original response failure.
        logger.warning("undelivered_search_context_cleanup_deferred")


@timed("contextual_run")
def run(
    engine: Engine,
    adapter: OpenSearch,
    settings: Settings,
    claims: Claims,
    request: ContextualFirst | ContextualCursor,
    *,
    facet: bool = False,
    ranking: CategoryRankingService | None = None,
) -> bytes:
    continuation = isinstance(request, ContextualCursor)
    if not continuation and not settings.search_indexed_enabled:
        raise AcceptanceError(
            409, "CONTEXTUAL_FACETS_UNAVAILABLE", "Contextual search is unavailable."
        )
    nonce = secrets.token_urlsafe(16)
    token_hash = hashlib.sha256(nonce.encode()).hexdigest()
    page = slot = 0
    if isinstance(request, ContextualCursor):
        token_hash, nonce, page, slot = decode(
            request.cursor, "facet" if facet else "hits", settings
        )
    pit = None
    retained = continuation
    undelivered_context = None
    engine_limit = min(settings.search_batch_bytes, settings.search_memory_bytes // 64)
    try:
        with (
            execution_deadline(settings.search_execution_seconds),
            indexed._budget(engine) as budget,
        ):
            with _engine_transaction(engine) as connection:
                prepared = connection.execute(
                    text(
                        "SELECT platform.prepare_contextual_request(:tenant,:source,:principal,:version,:token,:page,:continuation,:hit_page,:maximum)"
                    ),
                    {
                        "tenant": claims.tenant_id,
                        "source": claims.source_id,
                        "principal": claims.sub,
                        "version": claims.credential_version,
                        "token": token_hash,
                        "page": page,
                        "continuation": continuation,
                        "hit_page": not facet,
                        "maximum": min(
                            settings.search_aggregate_bytes, settings.search_batch_bytes
                        ),
                    },
                ).scalar_one()
                with span("contextual_validation"):
                    if not prepared["valid"]:
                        raise AcceptanceError(
                            401, "AUTHENTICATION_FAILED", "Source credentials are invalid."
                        )
                    if prepared.get("group_limit"):
                        raise AcceptanceError(
                            429,
                            "SEARCH_GROUP_LIMIT",
                            "Exact grouped continuation exceeds its group or query byte budget.",
                        )
                    row = prepared.get("session")
                    previous_groups = prepared.get("groups", [])
                    boundaries = []
                    after = replay = None
                    used = 0
                    if continuation:
                        if row is None:
                            raise invalid("INVALID_SEARCH_CURSOR")
                        if not row["live"]:
                            raise AcceptanceError(
                                410, "SEARCH_CURSOR_EXPIRED", "Search context expired."
                            )
                        for name in ("frozen_at", "expires_at"):
                            row[name] = datetime.fromisoformat(row[name])
                        boundaries = row["facet_boundaries"]
                        used = row["facet_bytes"]
                    generation = prepared["generation"]
                    if generation is not None:
                        generation["generation_id"] = UUID(generation["generation_id"])
                    suppressed = sorted(set(prepared["suppressed"]))
                    now = datetime.fromisoformat(prepared["now"])
                    admitted = prepared["admitted"]
                    if admitted is False:
                        raise AcceptanceError(
                            403,
                            "TRAFFIC_NOT_ADMITTED",
                            "This source is outside the serving rollout.",
                        )
                    if (
                        generation is None
                        or generation["generation_plan_id"] is None
                        or generation["policy_row"] is None
                    ):
                        raise AcceptanceError(
                            409,
                            "CONTEXTUAL_FACETS_UNAVAILABLE",
                            "A compatible managed generation and policy are required.",
                        )
                    if generation["physical_index"] != index_name(generation["generation_id"]):
                        raise EngineFailure("ENGINE_GENERATION_IDENTITY_INVALID")
                    compiled_index_construction.verify_plan_binding(
                        generation, generation["plan_row"]
                    )
                    compilation = generation["compilation_row"]
                    verify_registry_row(compilation, generation["registry_row"])
                    artifact = compiled_index_construction.verify_artifact_binding(
                        generation, compilation, _response(compilation).compiled_artifact
                    )
                    policy = generation["policy_row"]
                    bundle = verified(policy, artifact)
                    if policy["compiled_semantic_digest"] != generation["compiled_semantic_digest"]:
                        raise EngineFailure("ENGINE_POLICY_BINDING_INVALID")
                    original = (
                        ContextualFirst.model_validate(row["contextual_request"])
                        if row
                        else request
                    )
                    assert isinstance(original, ContextualFirst)
                    profile, normalized, binding, groups = resolve(artifact, bundle, original)
                    body = scoped_query(artifact, profile, claims.tenant_id, bundle, normalized)
                    lexical_body = body
                    plan = None
                    if row and "category_ranking" in row["contextual_policy_binding"]:
                        try:
                            plan = replay_plan(
                                row["contextual_policy_binding"]["category_ranking"],
                                claims,
                                generation,
                                artifact,
                                original,
                            )
                        except ValueError:
                            raise invalid("INVALID_SEARCH_CURSOR") from None
                        binding["category_ranking"] = plan.model_dump(mode="json")
                    elif row is None and ranking is not None:
                        proposed = ranking.plan(claims, generation, artifact, original)
                        if proposed is not None:
                            ranked_binding = {
                                **binding,
                                "category_ranking": proposed.model_dump(mode="json"),
                            }
                            if jsonb_bound(ranked_binding) <= 8192 and current_path(
                                connection, claims, proposed
                            ):
                                binding = ranked_binding
                                plan = proposed
                    choice = original.category_choice
                    if choice is not None:
                        if (
                            not plan
                            or plan.schema_version != "category-meanings-1"
                            or choice not in plan.category_ids
                        ):
                            raise fail("FACET_CATEGORY_INVALID")
                        # The same membership predicate as the count aggregation.
                        # Keep every existing clause, including the correction scope.
                        body["query"]["bool"]["filter"].append({"term": {"category_ids": choice}})
                    elif plan:
                        body = apply_boost(body, plan)
                    fingerprint = indexed._digest(
                        {
                            "request": normalized,
                            "binding": binding,
                            "policy": policy["policy_digest"],
                            "body": body,
                        }
                    )
                    expiry = now + timedelta(seconds=min(120, settings.search_cursor_seconds))
                    if row:
                        if row["compiled_semantic_digest"] != generation[
                            "compiled_semantic_digest"
                        ] or row["security_hash"] != indexed._digest(suppressed):
                            raise AcceptanceError(
                                409, "SEARCH_CURSOR_STALE", "Search suppression changed."
                            )
                        if (
                            row["request_hash"] != fingerprint
                            or row["contextual_policy_binding"] != binding
                            or row["contextual_policy_digest"] != policy["policy_digest"]
                        ):
                            raise invalid("INVALID_SEARCH_CURSOR")
                        pit, now, expiry = row["pit_id"], row["frozen_at"], row["expires_at"]
                        if facet:
                            if slot >= len(groups):
                                raise invalid("INVALID_SEARCH_CURSOR")
                            group = groups[slot]
                            previous = next(
                                (
                                    b["payload"]
                                    for b in boundaries
                                    if b["facet"] == group["id"] and b["page"] == page - 1
                                ),
                                None,
                            )
                            replay = next(
                                (
                                    b["payload"]
                                    for b in boundaries
                                    if b["facet"] == group["id"] and b["page"] == page
                                ),
                                None,
                            )
                            if (
                                previous is None
                                or not previous["metadata"]["next"]
                                or group["domain"]["kind"] != "open_keyword"
                            ):
                                raise invalid("INVALID_SEARCH_CURSOR")
                            after = previous["output"]
                            if replay is None and used + 2144 > 65536:
                                raise state_limit()
                        else:
                            after = row["boundary"]
                            if after is None:
                                raise invalid("INVALID_SEARCH_CURSOR")
                    operation = {
                        "kind": "contextual_facet"
                        if facet
                        else "contextual_hits"
                        if row
                        else "contextual_first",
                        "binding": budget["binding"],
                        "token": token_hash,
                        "page": page,
                        "request": fingerprint,
                        "suppressed": suppressed,
                        "security": indexed._digest(suppressed),
                        "digest": generation["compiled_semantic_digest"],
                        "version": generation["version"],
                        "epoch": generation["epoch"],
                        "pit": pit,
                        "now": now.isoformat(),
                        "expiry": expiry.isoformat(),
                        "size": normalized["size"],
                        "grouped": profile.grouping == "canonical_group",
                        "limit": settings.search_cursor_limit,
                        "compilation": generation["compilation_id"],
                        "policy_revision": policy["revision"],
                        "policy_digest": policy["policy_digest"],
                        "normalized": normalized,
                        "policy_binding": binding,
                        "after": after,
                    }
                    if facet:
                        assert previous is not None
                        operation.update(
                            facet=groups[slot]["id"],
                            browse_size=groups[slot]["browse_size"],
                            input_digest=previous["digest"],
                        )
                    bound(operation, 1048576, "session_state")
                    correction_tokens, correction_reason = (
                        query_correction.plan(artifact, original)
                        if original.suggest_corrections and not continuation
                        else ([], "unsupported_query")
                    )
                    correction_scope = deepcopy(lexical_body) if correction_tokens else None
                    body, source_fields, winner_sorts = retrieval(artifact, profile, body)
                budget["lease"] = connection.execute(
                    text(
                        "SELECT platform.acquire_indexed_budget(CAST(:generation AS uuid),CAST(:operation AS jsonb))"
                    ),
                    {
                        "generation": generation["generation_id"],
                        "operation": canonical_json(operation),
                    },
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
            if correction_scope is not None:
                correction_scope = freeze_time(correction_scope, now.isoformat())
                if suppressed:
                    correction_scope["query"]["bool"].setdefault("must_not", []).append(
                        {"terms": {"item_id": suppressed}}
                    )
            if pit is None:
                engine_limit = 32768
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
                with span("pit_decode"):
                    payload = response.json()
                if (
                    not isinstance(payload, dict)
                    or not isinstance(payload.get("pit_id"), str)
                    or not 1 <= len(payload["pit_id"]) <= 16384
                ):
                    raise EngineFailure("ENGINE_PIT_INVALID")
                pit = payload["pit_id"]
                complete_shards(payload)
            engine_limit = min(settings.search_batch_bytes, settings.search_memory_bytes // 64)
            size = normalized["size"]
            grouped = profile.grouping == "canonical_group"
            item_total = row["indexed_item_total"] if row else None
            group_total = row["indexed_group_total"] if row else None
            new_boundaries = []
            snapshot = row["facet_snapshot"] if row else None
            context = {
                "token": token(nonce, "context", 0, 0, settings),
                "expires_at": expiry.isoformat(),
            }
            query = {
                **body,
                "pit": {"id": pit},
                "size": 0 if facet else size + 1,
                "track_total_hits": not continuation,
                "_source": False if facet else source_fields,
            }
            if facet:
                group = groups[slot]
                query["aggs"] = {"g": aggregation(group, bundle["members"], after=after, more=True)}
            elif not row:
                query["aggs"] = {
                    f"g{i}": aggregation(g, bundle["members"]) for i, g in enumerate(groups)
                }
                if correction_scope is not None:
                    query["aggs"][query_correction.AGGREGATION] = query_correction.aggregation(
                        correction_scope, normalize_query_text(original.q), correction_tokens
                    )
            meanings = None
            meaning_boundary = None
            if not facet and not choice and plan and plan.schema_version == "category-meanings-1":
                meanings = MeaningPage(plan.category_ids, size, page)
                meanings.prepare(query, after, hit_fields(artifact, profile))
            elif after is not None and not facet:
                query["search_after"] = after
            hits = []
            if grouped and not facet:
                if row is None:
                    item_total, group_total = indexed._group_totals(adapter, settings, body, pit)
                hits = indexed._group_page(
                    adapter,
                    settings,
                    {k: v for k, v in query.items() if k != "aggs"},
                    body,
                    claims.tenant_id,
                    size,
                    after,
                    previous_groups,
                    winner_sorts=winner_sorts,
                )
                payload = (
                    indexed._json(
                        adapter,
                        settings,
                        {**body, "pit": {"id": pit}, "size": 0, "aggs": query["aggs"]},
                    )
                    if row is None
                    else {}
                )
            else:
                payload = indexed._json(adapter, settings, query)
                if not facet:
                    hits = parse_page(
                        adapter,
                        payload,
                        body,
                        claims.tenant_id,
                        size + 1,
                        winner_sorts=winner_sorts,
                    )
                    previous = meanings.after if meanings else after
                    for hit in hits:
                        if previous is not None and not order_before(
                            previous, hit["order"], body["sort"]
                        ):
                            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
                        previous = hit["order"]
                    if row is None:
                        total = payload["hits"].get("total")
                        if (
                            not isinstance(total, dict)
                            or total.get("relation") != "eq"
                            or type(total.get("value")) is not int
                            or total["value"] < len(hits)
                        ):
                            raise EngineFailure("ENGINE_TOTAL_INEXACT")
                        item_total = total["value"]
                    if meanings:
                        hits, meaning_boundary = meanings.merge(
                            adapter, payload, body, claims.tenant_id, hits
                        )
                        if item_total is None or min(len(hits), size + 1) != min(
                            size + 1, item_total - page * size
                        ):
                            raise EngineFailure("ENGINE_TOTAL_INEXACT")
            more = len(hits) > size
            if more and page >= 100000:
                raise AcceptanceError(429, "SEARCH_CURSOR_PAGE_LIMIT", "Hit page limit reached.")
            will_retain = retained or more or original.explore_facets and bool(groups)
            assert isinstance(item_total, int)
            if facet or row is None:
                results = []
                selected_groups = [(slot, groups[slot])] if facet else list(enumerate(groups))
                for i, g in selected_groups:
                    public, output = parse(
                        g,
                        payload["aggregations"]["g" if facet else f"g{i}"],
                        item_total,
                        after=after if facet else None,
                        more=facet,
                    )
                    metadata = {
                        "complete": public["complete"],
                        "completion_reason": public["completion_reason"],
                        "next": False,
                    }
                    if not public["complete"]:
                        if not original.explore_facets:
                            metadata["completion_reason"] = "exploration_not_requested"
                        elif page >= 40:
                            metadata["completion_reason"] = "page_limit"
                        elif used + 2 * 2144 > 65536:
                            metadata["completion_reason"] = "state_limit"
                        else:
                            metadata["next"] = True
                    # Resolve committed completion BEFORE reconstructing response and digest.
                    committed = (
                        replay
                        if facet
                        else next(
                            (
                                b["payload"]
                                for b in boundaries
                                if b["facet"] == g["id"] and b["page"] == 0
                            ),
                            None,
                        )
                    )
                    if committed is not None:
                        metadata = committed["metadata"]
                    public.update(
                        complete=metadata["complete"],
                        completion_reason=metadata["completion_reason"],
                        more_cursor=token(nonce, "facet", page + 1, i, settings)
                        if metadata["next"]
                        else None,
                    )
                    if g["domain"]["kind"] == "open_keyword" and will_retain:
                        boundary = {
                            "input": after if facet else None,
                            "output": output,
                            "metadata": metadata,
                            "digest": indexed._digest(public),
                            "content_digest": indexed._digest(
                                {
                                    k: v
                                    for k, v in public.items()
                                    if k not in ("complete", "completion_reason", "more_cursor")
                                }
                            ),
                        }
                        if facet and jsonb_bound(boundary) > 2048:
                            raise state_limit()
                        bound(boundary, 2048, "session_state")
                        new_boundaries.append({"facet": g["id"], "page": page, "payload": boundary})
                        used += jsonb_bound(boundary) + len(g["id"].encode()) + 32
                    results.append(public)
                if row is None:
                    available = {g["id"] for g in groups}
                    applicable = {
                        k: v
                        for k, v in bundle["facets"].items()
                        if v["scope"] is None
                        or binding["profile"]
                        and v["scope"] in original.category_scopes
                    }
                    availability = [
                        {
                            "id": g["id"],
                            "status": "available" if g["id"] in available else "not_requested",
                        }
                        for g in sorted(applicable.values(), key=lambda g: g["priority"])
                    ]
                    if binding["profile"] is None:
                        availability.append(
                            {
                                "id": "attributes",
                                "status": "not_applicable",
                                "reason": "profile_unavailable"
                                if len(original.category_scopes) == 1
                                else "single_category_required",
                            }
                        )
                    snapshot = {"facets": results, "availability": availability}
                    bound(snapshot, min(65536, settings.search_aggregate_bytes), "facet_snapshot")
            with span("contextual_response"):
                policy_identity = {
                    "revision": policy["revision"],
                    "digest": policy["policy_digest"],
                    "taxonomy_revision": binding["taxonomy"]["revision"]
                    if binding["taxonomy"]
                    else None,
                }
                public_response: dict[str, Any]
                explanation = None
                if facet:
                    public_response = {
                        "contract": "contextual-facets-v1",
                        "policy": policy_identity,
                        "context": context,
                        "facet": results[0],
                    }
                else:
                    selected = {}
                    definition = next(
                        (
                            f
                            for f in artifact.sort_contract.fields
                            if profile.sort and f.name == profile.sort.field
                        ),
                        None,
                    )
                    for hit in hits[:size]:
                        chosen = (
                            hit["selected_offer_id"]
                            if winner_sorts and (not meanings or "selected_offer_id" in hit)
                            else selected_offer(
                                hit,
                                qualifying_offers(hit, artifact, profile, now),
                                definition,
                                profile,
                            )
                        )
                        if chosen is not None:
                            selected[hit["item_id"]] = chosen
                    assert snapshot is not None
                    public_response = {
                        "contract": "contextual-facets-v1",
                        "items": [
                            {"item_id": h["item_id"], "title": h["title"]} for h in hits[:size]
                        ],
                        "selected_offers": selected,
                        "item_total": item_total,
                        "group_total": group_total,
                        "total_relation": "exact",
                        "total_scope": "indexed_pit_matches",
                        "total_unit": "item",
                        "compiled_semantic_digest": generation["compiled_semantic_digest"],
                        "generation_id": str(generation["generation_id"]),
                        "policy": policy_identity,
                        "category_scopes": original.category_scopes,
                        "profile_id": binding["profile"],
                        **snapshot,
                        "next_cursor": token(nonce, "hits", page + 1, 0, settings)
                        if more
                        else None,
                        "context": context if will_retain else None,
                    }
                    if choice is not None:
                        public_response["category_choice"] = choice
                    elif not continuation and meanings and ranking and plan:
                        suggestions = meanings.suggestions(
                            ranking.suggestion_labels(claims, generation, plan)
                        )
                        if len(suggestions) >= 2:
                            public_response["category_suggestions"] = suggestions
                    expansion = text_expansion(
                        profile.q,
                        bundle["normalized"].get("query_aliases", []),
                        profile.protected_identifiers,
                        original.text_mode,
                    )
                    interpretation = expansion.interpretation()
                    if interpretation is not None:
                        public_response["query_interpretation"] = interpretation
                    protected = bool(original.protected_identifiers)
                    text_role: Literal["eligibility", "ranking"] = (
                        "ranking" if protected else "eligibility"
                    )
                    if original.text_mode != "any_words":
                        public_response["text_matching"] = {
                            "mode": original.text_mode,
                            "aliases_applied": bool(expansion.rule_ids),
                            "text_role": text_role,
                        }
                    if not continuation:
                        correction = None
                        if original.suggest_corrections:
                            correction = (
                                query_correction.result("unsupported_query")
                                if original.text_mode != "any_words"
                                else query_correction.parse(
                                    adapter,
                                    payload,
                                    claims.tenant_id,
                                    normalize_query_text(original.q),
                                    correction_tokens,
                                    correction_reason,
                                    item_total,
                                )
                            )
                            public_response["query_correction"] = correction
                        analyzed_matching = any(
                            field.query_mode == "match" for field in artifact.search_contract.fields
                        )
                        explanation = SearchExplanation(
                            text_mode=original.text_mode,
                            text_role=text_role,
                            analyzed_matching=analyzed_matching,
                            aliases_applied=analyzed_matching and bool(expansion.rule_ids),
                            protected_identifiers=protected,
                            structured_filters=bool(original.filters),
                            category_scope=bool(original.category_scopes or choice),
                            outcome="matches" if item_total else "empty",
                            correction_reason=correction["reason"]
                            if correction is not None
                            else "not_requested",
                        )
                        public_response["search_explanation"] = explanation
                response_model = ContextualMoreResponse if facet else ContextualSearchResponse
                public_response = response_model.model_validate(public_response).model_dump(
                    mode="json"
                )
                worst_public = deepcopy(public_response)
                for group_result in [worst_public["facet"]] if facet else worst_public["facets"]:
                    group_result.update(
                        complete=False,
                        completion_reason="exploration_not_requested",
                        more_cursor="x" * 128,
                    )
                try:
                    serialize(worst_public, settings)
                except AcceptanceError:
                    # Optional labels must not displace an otherwise valid page.
                    if "category_suggestions" not in public_response:
                        raise
                    del (
                        public_response["category_suggestions"],
                        worst_public["category_suggestions"],
                    )
                    serialize(worst_public, settings)
                raw = serialize(public_response, settings)
            committed = indexed._finalize(
                engine,
                budget,
                {
                    "pit": pit,
                    "more": more,
                    "boundary": (meaning_boundary or hits[size - 1]["order"]) if more else None,
                    "groups": [h["group_key"] for h in hits[:size]] if grouped and more else None,
                    "item_total": item_total,
                    "group_total": group_total,
                    "facets": snapshot if row is None else None,
                    "boundaries": new_boundaries,
                },
            )
            budget["released"] = True
            retained = bool(will_retain)
            if retained and not continuation:
                undelivered_context = context["token"]
            if committed:
                if facet:
                    stored = committed["boundaries"][0]["payload"]
                    metadata = stored["metadata"]
                    public_response["facet"].update(
                        complete=metadata["complete"],
                        completion_reason=metadata["completion_reason"],
                        more_cursor=token(nonce, "facet", page + 1, slot, settings)
                        if metadata["next"]
                        else None,
                    )
                    if indexed._digest(public_response["facet"]) != stored["digest"]:
                        raise EngineFailure("ENGINE_FACET_REPLAY_CONFLICT")
                elif committed["snapshot"] is not None:
                    public_response.update(committed["snapshot"])
                raw = serialize(public_response, settings)
        if explanation is not None:
            explanation_diagnostics.record(explanation)
        undelivered_context = None
        return raw
    except EngineFailure as exc:
        if str(exc) == "ENGINE_RESPONSE_BYTE_LIMIT":
            raise limit("engine_decoded", engine_limit) from exc
        raise AcceptanceError(
            503, "SEARCH_UNAVAILABLE", "Search is temporarily unavailable.", retryable=True
        ) from exc
    finally:
        if undelivered_context is not None:
            discard_undelivered_context(engine, adapter, settings, claims, undelivered_context)
        elif pit is not None and not retained:
            indexed._close(adapter, pit)
