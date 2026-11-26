"""Customer search readiness and immutable reviewed alias publication."""

from copy import deepcopy
from typing import Any, cast

from sqlalchemy import Connection, Engine, text

from search_platform.configuration.alias_suggestions import suggest
from search_platform.configuration.catalog_alias_candidates import load_brand_candidates
from search_platform.configuration.contextual_facets_store import publish, response
from search_platform.configuration.lexical_registry_compilation_store import load_verified
from search_platform.configuration.query_aliases import compile_aliases
from search_platform.configuration.search_tuning_lifecycle import load_decisions
from search_platform.configuration.search_tuning_state import ActiveConfiguration, active
from search_platform.contracts.contextual_facets import PolicyPublication
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.search_tuning import AliasPreparation, AliasPublication
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def suggestion_candidates(
    connection: Connection, tenant: str, rules: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    brands = load_brand_candidates(connection, tenant)
    return suggest([brand["name"] for brand in brands], rules, declared=brands, limit=2048)


def status(engine: Engine, claims: Claims, indexed_enabled: bool) -> dict[str, Any]:
    with authenticated_transaction(engine, claims, compact=True) as (connection, _):
        state = active(connection, claims)
        normalized = state.bundle["normalized"] if state.bundle else {}
        rules = normalized.get("query_aliases", [])
        candidates = suggestion_candidates(connection, claims.tenant_id, rules)
        dismissed = load_decisions(connection, claims.tenant_id)
    gaps = state.gaps(indexed_enabled)
    pending = [candidate for candidate in candidates if candidate["id"] not in dismissed]
    return {
        "status": "not_ready" if gaps else "ready",
        "readiness": {"ready": not gaps, "gaps": gaps},
        "active_compilation_id": state.generation["compilation_id"] if state.generation else None,
        "policy_revision": normalized.get("revision"),
        "rules": rules,
        "suggestions": pending[:32],
        "dismissed_suggestions": [
            candidate for candidate in candidates if candidate["id"] in dismissed
        ][:256],
        "dismissed_count": len(dismissed),
        "has_more_suggestions": len(pending) > 32,
        "scopes": [
            {"id": scope["id"], "profile_id": scope["profile_id"]}
            for scope in normalized.get("scopes", [])
        ],
        "available_facets": [
            {"id": key, "scope": value["scope"]}
            for key, value in (state.bundle["facets"].items() if state.bundle else [])
        ],
    }


def _result(value: Any) -> dict[str, Any]:
    return {
        "status": "published",
        "publication_id": value.publication_id,
        "policy_revision": value.revision,
        "rules": value.bundle["normalized"].get("query_aliases", []),
    }


def _base(state: ActiveConfiguration, compilation: str) -> dict[str, Any]:
    if state.generation is None or state.generation["compilation_id"] != compilation:
        raise AcceptanceError(409, "SEARCH_CONFIGURATION_CHANGED", "Refresh search configuration.")
    if state.artifact is None:
        raise AcceptanceError(
            409, "CONTEXTUAL_FACETS_UNAVAILABLE", "A compatible managed generation is required."
        )
    if state.bundle:
        return deepcopy(state.bundle["normalized"])
    # A baseline supports ordinary search and configured global brand facets.
    # Taxonomy/profile eligibility requires an explicit contextual configuration.
    facets = [
        {
            "id": field.name,
            "field": field.name,
            "priority": index,
            "domain": {"kind": "open_keyword"},
        }
        for index, field in enumerate(state.artifact.facet_contract)
        if field.path == "brand_id"
    ][:2]
    return {
        "schema_version": "1.1",
        "compilation_id": compilation,
        "compiled_semantic_digest": state.generation["compiled_semantic_digest"],
        "revision": 1,
        "global_facets": facets,
        "default_global_facets": [facet["id"] for facet in facets],
    }


def save(
    engine: Engine, claims: Claims, body: AliasPublication | AliasPreparation, request_id: str
) -> dict[str, Any]:
    rules = body.rules if isinstance(body, AliasPublication) else []
    normalized_rules = compile_aliases(rules)
    with authenticated_transaction(engine, claims, compact=True) as (connection, context):
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.contextual_facet_policy_revision
              WHERE tenant_id=:tenant AND compilation_id=:compilation
                AND publication_id=:publication"""),
                {
                    "tenant": context.tenant_id,
                    "compilation": body.compilation_id,
                    "publication": body.publication_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if existing:
            if existing.get("restored_from_revision") is not None:
                raise AcceptanceError(
                    409, "IDEMPOTENCY_CONFLICT", "Publication belongs to a restore operation."
                )
            _, artifact = load_verified(connection, context.tenant_id, body.compilation_id)
            value = response(existing, artifact, True)
            if (
                existing["expected_head_revision"] != body.expected_head_revision
                or cast(dict[str, Any], value.bundle["normalized"]).get("query_aliases", [])
                != normalized_rules
            ):
                raise AcceptanceError(409, "IDEMPOTENCY_CONFLICT", "Publication content changed.")
            return _result(value)
        state = active(connection, claims)
        candidate = _base(state, body.compilation_id)
        if isinstance(body, AliasPreparation) and state.bundle is not None:
            raise AcceptanceError(409, "CONTEXTUAL_POLICY_HEAD_CONFLICT", "Policy already exists.")
        if isinstance(body, AliasPublication) and state.bundle is None:
            raise AcceptanceError(
                409, "CONTEXTUAL_FACETS_UNAVAILABLE", "Prepare search policy first."
            )
    candidate.update(
        schema_version="1.1",
        revision=(body.expected_head_revision or 0) + 1,
        query_aliases=[rule.model_dump(mode="json", exclude_none=True) for rule in rules],
    )
    value = publish(
        engine,
        claims,
        PolicyPublication.model_validate(
            {
                "publication_id": body.publication_id,
                "expected_head_revision": body.expected_head_revision,
                "candidate": candidate,
            }
        ),
        request_id,
    )
    return _result(value)
