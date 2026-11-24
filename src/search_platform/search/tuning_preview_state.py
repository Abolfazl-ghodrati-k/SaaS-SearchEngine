"""Admit bounded draft comparisons under the normal accepted-work source fences."""

from copy import deepcopy
from typing import Any

from sqlalchemy import Engine, text

from search_platform.configuration.contextual_facets import compile_policy
from search_platform.configuration.search_tuning_state import active
from search_platform.configuration.settings import Settings
from search_platform.contracts.contextual_facets import ContextualFacetPolicy
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.search_tuning import AliasPreview
from search_platform.indexing.document import canonical_json
from search_platform.search.contextual_facets import resolve, scoped_query
from search_platform.search.offer_retrieval import retrieval
from search_platform.search.query_aliases import expand_query
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def prepare(
    engine: Engine,
    settings: Settings,
    claims: Claims,
    request: AliasPreview,
    budget: dict[str, Any],
) -> dict[str, Any]:
    with authenticated_transaction(engine, claims, compact=True) as (connection, _):
        state = active(connection, claims)
        state.require(request.compilation_id, indexed_enabled=settings.search_indexed_enabled)
        generation, artifact, bundle = state.generation, state.artifact, state.bundle
        assert generation is not None and artifact is not None and bundle is not None
        original = request.search_request(min(5, artifact.pagination_contract.maximum_size))
        candidate = deepcopy(bundle["normalized"])
        candidate.update(
            schema_version="1.1",
            query_aliases=[
                *[r for r in candidate.get("query_aliases", []) if r["id"] != request.rule.id],
                request.rule.model_dump(mode="json", exclude_none=True),
            ],
        )
        draft = compile_policy(ContextualFacetPolicy.model_validate(candidate), artifact)
        expansion = expand_query(
            original.q, draft["normalized"].get("query_aliases", []), original.protected_identifiers
        )
        if request.mode == "positive" and request.rule.id not in expansion.rule_ids:
            raise AcceptanceError(
                422,
                "ALIAS_PREVIEW_NOT_APPLIED",
                "Test a query containing the candidate alias phrase.",
            )
        profile, normalized, _, _ = resolve(artifact, bundle, original)
        before = scoped_query(artifact, profile, claims.tenant_id, bundle, normalized)
        after = scoped_query(artifact, profile, claims.tenant_id, draft, normalized)
        now = state.now
        operation = {
            "kind": "lexical",
            "binding": budget["binding"],
            "suppressed": state.suppressed,
        }
        if not connection.execute(text("SELECT platform.acquire_alias_preview()")).scalar_one():
            raise AcceptanceError(
                429,
                "ALIAS_PREVIEW_LIMIT",
                "The free preview limit is 20 comparisons per hour for this account.",
                retryable=True,
            )
        budget["lease"] = connection.execute(
            text(
                "SELECT platform.acquire_indexed_budget(CAST(:generation AS uuid),CAST(:operation AS jsonb))"
            ),
            {"generation": generation["generation_id"], "operation": canonical_json(operation)},
        ).scalar_one()
        if budget["lease"] is None:
            raise AcceptanceError(
                429,
                "SEARCH_RATE_OR_CONCURRENCY_LIMIT",
                "Search admission budget is exhausted.",
                retryable=True,
            )
        before, source_fields, winner_sorts = retrieval(artifact, profile, before)
        after, _, _ = retrieval(artifact, profile, after)
    return {
        "before": before,
        "after": after,
        "source_fields": source_fields,
        "winner_sorts": winner_sorts,
        "generation": generation,
        "suppressed": state.suppressed,
        "now": now,
        "size": normalized["size"],
        "applied_rule_ids": list(expansion.rule_ids),
        "expanded_queries": list(expansion.queries[1:]),
    }
