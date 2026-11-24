"""Restore aliases as a new revision while preserving the current policy settings."""

from copy import deepcopy
from typing import Any

from sqlalchemy import Engine, text

from search_platform.configuration.contextual_facets import compile_policy, digest
from search_platform.configuration.contextual_facets_store import verified
from search_platform.configuration.lexical_registry_compilation_store import load_verified
from search_platform.configuration.search_tuning_state import active
from search_platform.contracts.contextual_facets import ContextualFacetPolicy
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.search_tuning import AliasRestore
from search_platform.indexing.document import canonical_json
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def restore(engine: Engine, claims: Claims, body: AliasRestore, request_id: str) -> dict[str, Any]:
    with authenticated_transaction(engine, claims, compact=True) as (connection, context):
        params: dict[str, Any] = {
            "tenant": context.tenant_id,
            "compilation": body.compilation_id,
            "publication": body.publication_id,
            "expected": body.expected_head_revision,
            "target": body.target_revision,
            "principal": claims.sub,
            "source": claims.source_id,
            "request": request_id,
        }
        identity = f"contextual:{len(context.tenant_id)}:{context.tenant_id}{len(body.compilation_id)}:{body.compilation_id}"
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
            {"identity": identity},
        )
        _, artifact = load_verified(connection, context.tenant_id, body.compilation_id)
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.contextual_facet_policy_revision
          WHERE tenant_id=:tenant AND compilation_id=:compilation AND publication_id=:publication"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if (
                existing["restored_from_revision"] != body.target_revision
                or existing["expected_head_revision"] != body.expected_head_revision
            ):
                raise AcceptanceError(409, "IDEMPOTENCY_CONFLICT", "Restoration content changed.")
            bundle = verified(existing, artifact)
            return {
                "status": "published",
                "publication_id": body.publication_id,
                "policy_revision": existing["revision"],
                "rules": bundle["normalized"].get("query_aliases", []),
            }
        state = active(connection, claims)
        if state.generation is None or state.generation["compilation_id"] != body.compilation_id:
            raise AcceptanceError(
                409, "SEARCH_CONFIGURATION_CHANGED", "Refresh search configuration."
            )
        if state.bundle is None:
            raise AcceptanceError(
                409, "CONTEXTUAL_FACETS_UNAVAILABLE", "Prepare search policy first."
            )
        current = state.bundle["normalized"]
        if current["revision"] != body.expected_head_revision:
            raise AcceptanceError(409, "CONTEXTUAL_POLICY_HEAD_CONFLICT", "Policy head changed.")
        if body.target_revision >= current["revision"]:
            raise AcceptanceError(
                422, "INVALID_ALIAS_RESTORE", "Choose an earlier policy revision."
            )
        historical = (
            connection.execute(
                text("""SELECT * FROM platform.contextual_facet_policy_revision
          WHERE tenant_id=:tenant AND compilation_id=:compilation AND revision=:target"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if historical is None:
            raise AcceptanceError(404, "CONTEXTUAL_POLICY_NOT_FOUND", "Policy was not found.")
        previous = verified(historical, artifact)
        candidate = deepcopy(current)
        candidate.update(
            schema_version="1.1",
            revision=current["revision"] + 1,
            query_aliases=previous["normalized"].get("query_aliases", []),
        )
        bundle = compile_policy(ContextualFacetPolicy.model_validate(candidate), artifact)
        params.update(
            revision=candidate["revision"],
            compiled=candidate["compiled_semantic_digest"],
            digest=digest(bundle),
            bundle=canonical_json(bundle),
        )
        connection.execute(
            text("""INSERT INTO platform.contextual_facet_policy_revision
          (tenant_id,compilation_id,revision,compiled_semantic_digest,schema_version,compiler_version,
           bundle,policy_digest,publication_id,expected_head_revision,principal_id,source_id,request_id,
           restored_from_revision)
          VALUES(:tenant,:compilation,:revision,:compiled,'1.1','1.1',CAST(:bundle AS jsonb),:digest,
            :publication,:expected,:principal,:source,:request,:target)"""),
            params,
        )
        connection.execute(
            text("""UPDATE platform.contextual_facet_policy_head
          SET revision=:revision,policy_digest=:digest
          WHERE tenant_id=:tenant AND compilation_id=:compilation"""),
            params,
        )
        return {
            "status": "published",
            "publication_id": body.publication_id,
            "policy_revision": candidate["revision"],
            "rules": bundle["normalized"].get("query_aliases", []),
        }
