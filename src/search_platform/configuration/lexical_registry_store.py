"""Transactional tenant-scoped lexical registry revision publication and reads."""

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, RowMapping, text

from search_platform.configuration.lexical_registry import digest, normalize
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import (
    LexicalRegistryHeadResponse,
    LexicalRegistryPublicationRequest,
    LexicalRegistryPublicationResponse,
    LexicalRegistryRevisionResponse,
    NormalizedLexicalRegistry,
)
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def reconstruct_normalized(row: RowMapping | Mapping[str, Any]) -> NormalizedLexicalRegistry:
    value = NormalizedLexicalRegistry.model_validate(row["normalized_configuration"])
    if digest(value) != row["semantic_digest"]:
        raise AcceptanceError(
            500,
            "REGISTRY_INTEGRITY_FAILURE",
            "Stored lexical registry integrity verification failed.",
        )
    return value


def _revision_response(
    row: RowMapping, *, duplicate: bool | None = None
) -> LexicalRegistryRevisionResponse | LexicalRegistryPublicationResponse:
    values: dict[str, Any] = {
        "tenant_id": row["tenant_id"],
        "registry_id": row["registry_id"],
        "revision": row["revision"],
        "schema_version": row["schema_version"],
        "surface": row["surface"],
        "semantic_digest": row["semantic_digest"],
        "normalized_configuration": reconstruct_normalized(row),
        "publication_id": row["publication_id"],
        "expected_head_revision": row["expected_head_revision"],
        "principal_id": row["principal_id"],
        "source_id": row["source_id"],
        "request_id": row["request_id"],
        "published_at": row["published_at"],
    }
    if duplicate is None:
        return LexicalRegistryRevisionResponse(**values)
    return LexicalRegistryPublicationResponse(**values, duplicate=duplicate)


def publish(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    publication: LexicalRegistryPublicationRequest,
    request_id: str,
) -> LexicalRegistryPublicationResponse:
    if publication.candidate.registry_id != registry_id:
        raise AcceptanceError(
            400,
            "INVALID_REQUEST",
            "Path registry_id must equal candidate registry_id.",
        )
    normalized = normalize(publication.candidate)
    semantic_digest = digest(normalized)
    with authenticated_transaction(engine, claims) as (connection, context):
        # Serialize first creation as well as later head advancement for this tenant/registry.
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
            {"identity": f"{len(context.tenant_id)}:{context.tenant_id}{registry_id}"},
        )
        params: dict[str, Any] = {
            "tenant": context.tenant_id,
            "registry": registry_id,
            "revision": publication.candidate.revision,
            "publication": publication.publication_id,
            "expected": publication.expected_head_revision,
            "digest": semantic_digest,
        }
        existing_publication = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_revision
                  WHERE tenant_id=:tenant AND registry_id=:registry
                    AND publication_id=:publication"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing_publication is not None:
            if (
                existing_publication["revision"] != publication.candidate.revision
                or existing_publication["semantic_digest"] != semantic_digest
                or existing_publication["expected_head_revision"]
                != publication.expected_head_revision
            ):
                raise AcceptanceError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "Publication identity already has different content or preconditions.",
                )
            response = _revision_response(existing_publication, duplicate=True)
            assert isinstance(response, LexicalRegistryPublicationResponse)
            return response

        head = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_head
                  WHERE tenant_id=:tenant AND registry_id=:registry FOR UPDATE"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if head is None:
            if publication.expected_head_revision is not None:
                raise AcceptanceError(
                    409,
                    "REGISTRY_HEAD_CONFLICT",
                    "Registry has no current publication head.",
                    details={"current_state": "absent"},
                )
            required_revision = 1
        else:
            if publication.expected_head_revision != head["revision"]:
                raise AcceptanceError(
                    409,
                    "REGISTRY_HEAD_CONFLICT",
                    "Expected registry head is stale.",
                    details={
                        "expected_revision": publication.expected_head_revision or "absent",
                        "current_revision": head["revision"],
                    },
                )
            required_revision = head["revision"] + 1
        if publication.candidate.revision != required_revision:
            raise AcceptanceError(
                409,
                "REVISION_SEQUENCE_CONFLICT",
                "Registry revisions must advance exactly by one.",
                details={"required_revision": required_revision},
            )
        if head is not None and semantic_digest == head["semantic_digest"]:
            raise AcceptanceError(
                409,
                "NO_SEMANTIC_CHANGE",
                "A new revision must change normalized registry semantics.",
            )
        revision_exists = connection.execute(
            text("""SELECT 1 FROM platform.lexical_registry_revision
              WHERE tenant_id=:tenant AND registry_id=:registry AND revision=:revision"""),
            params,
        ).scalar_one_or_none()
        if revision_exists is not None:
            raise AcceptanceError(
                409,
                "REVISION_REUSE_CONFLICT",
                "Registry revision already exists and is immutable.",
            )

        published_at = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        assert isinstance(published_at, datetime)
        params.update(
            schema=publication.candidate.schema_version,
            surface=publication.candidate.surface,
            normalized=json.dumps(
                normalized.model_dump(mode="json"),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ),
            principal=claims.sub,
            source=claims.source_id,
            request=request_id,
            published=published_at,
        )
        row = (
            connection.execute(
                text("""INSERT INTO platform.lexical_registry_revision
                  (tenant_id,registry_id,revision,schema_version,surface,semantic_digest,
                   normalized_configuration,publication_id,expected_head_revision,
                   principal_id,source_id,request_id,published_at)
                  VALUES (:tenant,:registry,:revision,:schema,:surface,:digest,
                    CAST(:normalized AS jsonb),:publication,:expected,
                    :principal,:source,:request,:published)
                  RETURNING *"""),
                params,
            )
            .mappings()
            .one()
        )
        if head is None:
            connection.execute(
                text("""INSERT INTO platform.lexical_registry_head
                  (tenant_id,registry_id,revision,semantic_digest,publication_id,published_at)
                  VALUES (:tenant,:registry,:revision,:digest,:publication,:published)"""),
                params,
            )
        else:
            updated = connection.execute(
                text("""UPDATE platform.lexical_registry_head
                  SET revision=:revision,semantic_digest=:digest,
                    publication_id=:publication,published_at=:published
                  WHERE tenant_id=:tenant AND registry_id=:registry
                    AND revision=:expected"""),
                params,
            )
            if updated.rowcount != 1:
                raise AcceptanceError(
                    409,
                    "REGISTRY_HEAD_CONFLICT",
                    "Registry head changed during publication.",
                )
        response = _revision_response(row, duplicate=False)
        assert isinstance(response, LexicalRegistryPublicationResponse)
        return response


def read_revision(
    engine: Engine, claims: Claims, registry_id: str, revision: int
) -> LexicalRegistryRevisionResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_revision
                  WHERE tenant_id=:tenant AND registry_id=:registry AND revision=:revision"""),
                {"tenant": context.tenant_id, "registry": registry_id, "revision": revision},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(
                404,
                "REGISTRY_REVISION_NOT_FOUND",
                "Lexical registry revision was not found.",
            )
        response = _revision_response(row)
        assert isinstance(response, LexicalRegistryRevisionResponse)
        return response


def read_head(engine: Engine, claims: Claims, registry_id: str) -> LexicalRegistryHeadResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT h.*,r.schema_version,r.surface
                  FROM platform.lexical_registry_head h
                  JOIN platform.lexical_registry_revision r
                    USING (tenant_id,registry_id,revision,semantic_digest)
                  WHERE h.tenant_id=:tenant AND h.registry_id=:registry"""),
                {"tenant": context.tenant_id, "registry": registry_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(
                404,
                "REGISTRY_NOT_FOUND",
                "Lexical registry was not found.",
            )
        return LexicalRegistryHeadResponse(
            tenant_id=row["tenant_id"],
            registry_id=row["registry_id"],
            revision=row["revision"],
            schema_version=row["schema_version"],
            surface=row["surface"],
            semantic_digest=row["semantic_digest"],
            publication_id=row["publication_id"],
            published_at=row["published_at"],
        )
