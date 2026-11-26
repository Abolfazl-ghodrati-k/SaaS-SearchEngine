"""Tenant-authenticated immutable policy publication and freshly verified reads."""

from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Engine, RowMapping, text

from search_platform.configuration.contextual_facets import compile_policy, digest
from search_platform.configuration.lexical_registry_compilation import compiled_digest
from search_platform.configuration.lexical_registry_compilation_store import load_verified
from search_platform.contracts.contextual_facets import (
    ContextualFacetPolicy,
    PolicyPublication,
    PolicyResponse,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.indexing.document import canonical_json
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def verified(
    row: Mapping[str, Any] | RowMapping, artifact: CompiledLexicalRegistry
) -> dict[str, Any]:
    bundle = row["bundle"]
    try:
        valid = (
            row["compiler_version"] in ("1.0", "1.1")
            and row["schema_version"] == row["compiler_version"]
            and bundle["compiler_version"] == row["compiler_version"]
            and bundle["normalized"]["schema_version"] == row["schema_version"]
            and row["compiled_semantic_digest"] == compiled_digest(artifact)
            and digest(bundle) == row["policy_digest"]
            and compile_policy(ContextualFacetPolicy.model_validate(bundle["normalized"]), artifact)
            == bundle
            and bundle["normalized"]["compilation_id"] == row["compilation_id"]
            and bundle["normalized"]["compiled_semantic_digest"] == row["compiled_semantic_digest"]
            and bundle["normalized"]["revision"] == row["revision"]
        )
    except (AcceptanceError, ValidationError, KeyError, TypeError, UnicodeError):
        valid = False
    if not valid:
        raise AcceptanceError(
            500,
            "CONTEXTUAL_POLICY_INTEGRITY_FAILURE",
            "Stored contextual policy failed verification.",
        )
    return dict(bundle)


def response(
    row: Mapping[str, Any] | RowMapping, artifact: CompiledLexicalRegistry, duplicate: bool = False
) -> PolicyResponse:
    return PolicyResponse(
        **{k: row[k] for k in PolicyResponse.model_fields if k not in ("bundle", "duplicate")},
        bundle=verified(row, artifact),
        duplicate=duplicate,
    )


def publish(
    engine: Engine, claims: Claims, publication: PolicyPublication, request_id: str
) -> PolicyResponse:
    candidate = publication.candidate
    with authenticated_transaction(engine, claims) as (connection, context):
        compilation, artifact = load_verified(
            connection, context.tenant_id, candidate.compilation_id
        )
        if compilation["compiled_semantic_digest"] != candidate.compiled_semantic_digest:
            raise AcceptanceError(422, "INVALID_CONTEXTUAL_POLICY", "Compilation digest mismatch.")
        bundle = compile_policy(candidate, artifact)
        params = {
            "tenant": context.tenant_id,
            "compilation": candidate.compilation_id,
            "revision": candidate.revision,
            "digest": digest(bundle),
            "bundle": canonical_json(bundle),
            "compiled": candidate.compiled_semantic_digest,
            "publication": publication.publication_id,
            "expected": publication.expected_head_revision,
            "principal": claims.sub,
            "source": claims.source_id,
            "request": request_id,
            "schema": candidate.schema_version,
        }
        identity = f"contextual:{len(context.tenant_id)}:{context.tenant_id}{len(candidate.compilation_id)}:{candidate.compilation_id}"
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
            {"identity": identity},
        )
        existing = (
            connection.execute(
                text(
                    "SELECT * FROM platform.contextual_facet_policy_revision WHERE tenant_id=:tenant AND compilation_id=:compilation AND publication_id=:publication"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if existing.get("restored_from_revision") is not None:
                raise AcceptanceError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "Publication identifier belongs to an alias restoration.",
                )
            if (
                existing["policy_digest"] != params["digest"]
                or existing["expected_head_revision"] != publication.expected_head_revision
            ):
                raise AcceptanceError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "Publication has different content or preconditions.",
                )
            return response(existing, artifact, True)
        head = (
            connection.execute(
                text(
                    "SELECT * FROM platform.contextual_facet_policy_head WHERE tenant_id=:tenant AND compilation_id=:compilation FOR UPDATE"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if (head["revision"] if head else None) != publication.expected_head_revision:
            raise AcceptanceError(409, "CONTEXTUAL_POLICY_HEAD_CONFLICT", "Policy head changed.")
        if candidate.revision != (head["revision"] + 1 if head else 1):
            raise AcceptanceError(
                409, "REVISION_SEQUENCE_CONFLICT", "Policy revisions must advance by one."
            )
        row = (
            connection.execute(
                text("""INSERT INTO platform.contextual_facet_policy_revision
          (tenant_id,compilation_id,revision,compiled_semantic_digest,schema_version,compiler_version,bundle,policy_digest,publication_id,expected_head_revision,principal_id,source_id,request_id)
          VALUES(:tenant,:compilation,:revision,:compiled,:schema,:schema,CAST(:bundle AS jsonb),:digest,:publication,:expected,:principal,:source,:request) RETURNING *"""),
                params,
            )
            .mappings()
            .one()
        )
        connection.execute(
            text("""INSERT INTO platform.contextual_facet_policy_head(tenant_id,compilation_id,revision,policy_digest)
          VALUES(:tenant,:compilation,:revision,:digest) ON CONFLICT(tenant_id,compilation_id) DO UPDATE
          SET revision=excluded.revision,policy_digest=excluded.policy_digest"""),
            params,
        )
        return response(row, artifact)


def read(
    engine: Engine, claims: Claims, compilation_id: str, revision: int | None = None
) -> PolicyResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        _, artifact = load_verified(connection, context.tenant_id, compilation_id)
        row = (
            connection.execute(
                text("""SELECT r.* FROM platform.contextual_facet_policy_revision r
          LEFT JOIN platform.contextual_facet_policy_head h USING(tenant_id,compilation_id)
          WHERE r.tenant_id=:tenant AND r.compilation_id=:compilation AND r.revision=COALESCE(:revision,h.revision)"""),
                {"tenant": context.tenant_id, "compilation": compilation_id, "revision": revision},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "CONTEXTUAL_POLICY_NOT_FOUND", "Policy was not found.")
        return response(row, artifact)
