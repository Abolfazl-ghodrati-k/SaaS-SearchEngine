"""Transactional persistence for deterministic lexical registry compilations."""

import json
from collections.abc import Mapping
from datetime import datetime
from functools import lru_cache
from typing import Any

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.configuration.lexical_registry_compilation import (
    ARTIFACT_SCHEMA_VERSION,
    canonical_artifact,
    compile_registry,
    compiled_digest,
)
from search_platform.configuration.lexical_registry_store import reconstruct_normalized
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import (
    CompiledLexicalRegistry,
    LexicalRegistryCompilationCreationResponse,
    LexicalRegistryCompilationRequest,
    LexicalRegistryCompilationResponse,
)
from search_platform.infrastructure.performance import timed
from search_platform.tenancy.authentication import Claims, authenticated_transaction


@lru_cache(maxsize=128)
def _compiled_registry_digest(configuration: str, compiler: str) -> str:
    from search_platform.contracts.lexical_registry import NormalizedLexicalRegistry

    # Only pure compilation is cached. Every request still reads and hashes the
    # exact stored registry/artifact and checks all generation/credential fences.
    normalized = NormalizedLexicalRegistry.model_validate_json(configuration)
    return compiled_digest(compile_registry(normalized, compiler))


def _verify_registry(connection: Connection, compilation: RowMapping) -> None:
    registry = (
        connection.execute(
            text("""SELECT * FROM platform.lexical_registry_revision
              WHERE tenant_id=:tenant AND registry_id=:registry
                AND revision=:revision AND semantic_digest=:digest"""),
            {
                "tenant": compilation["tenant_id"],
                "registry": compilation["registry_id"],
                "revision": compilation["registry_revision"],
                "digest": compilation["registry_semantic_digest"],
            },
        )
        .mappings()
        .one_or_none()
    )
    verify_registry_row(compilation, registry)


@timed("registry_verification")
def verify_registry_row(
    compilation: RowMapping | Mapping[str, Any], registry: RowMapping | Mapping[str, Any] | None
) -> None:
    if registry is None:
        raise AcceptanceError(
            500,
            "COMPILATION_INPUT_INTEGRITY_FAILURE",
            "Stored compilation input binding verification failed.",
        )
    raw = json.dumps(
        registry["normalized_configuration"],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    configuration = _registry_configuration(raw, registry["semantic_digest"])
    if (
        compilation["compiler_version"] in ("1.0", "1.1")
        and _compiled_registry_digest(
            configuration,
            compilation["compiler_version"],
        )
        != compilation["compiled_semantic_digest"]
    ):
        raise AcceptanceError(
            500,
            "COMPILED_ARTIFACT_INTEGRITY_FAILURE",
            "Compiled semantics do not match the versioned canonical compiler.",
        )


# Administrative repair can change these rows; neither stored digests nor IDs
# justify skipping fresh reads. Keys include exact freshly loaded JSON bytes and
# every interpretation version/digest. Oversized values bypass bounded caches.
CACHE_CONTENT_BYTES = 65536


@lru_cache(maxsize=64)
def _registry_configuration_cached(content: str, digest: str) -> str:
    normalized = reconstruct_normalized(
        {"normalized_configuration": json.loads(content), "semantic_digest": digest}
    )
    return json.dumps(
        normalized.model_dump(mode="json"),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _registry_configuration(content: str, digest: str) -> str:
    verifier = (
        _registry_configuration_cached
        if len(content.encode()) <= CACHE_CONTENT_BYTES
        else _registry_configuration_cached.__wrapped__
    )
    return verifier(content, digest)


@lru_cache(maxsize=64)
def _validated_artifact(
    content: str, compiler: str, schema: str, digest: str
) -> CompiledLexicalRegistry:
    if compiler not in ("1.0", "1.1"):
        raise AcceptanceError(
            500,
            "COMPILER_VERSION_UNSUPPORTED",
            "Stored compilation uses an unsupported compiler version.",
        )
    artifact = CompiledLexicalRegistry.model_validate_json(content)
    if (
        schema != ARTIFACT_SCHEMA_VERSION
        or artifact.artifact_schema_version != ARTIFACT_SCHEMA_VERSION
    ):
        raise AcceptanceError(
            500,
            "COMPILED_ARTIFACT_SCHEMA_UNSUPPORTED",
            "Stored compilation uses an unsupported artifact schema.",
        )
    expected_analyzer = "catalog_text_v1" if compiler == "1.0" else "catalog_text_v2"
    if any(
        analyzer.name != expected_analyzer
        for analyzer in artifact.index_contract.settings.analyzers
    ):
        raise AcceptanceError(
            500,
            "COMPILATION_SEMANTICS_MISMATCH",
            "Compiler analyzer identity does not match artifact.",
        )
    if compiled_digest(artifact) != digest:
        raise AcceptanceError(
            500,
            "COMPILED_ARTIFACT_INTEGRITY_FAILURE",
            "Stored compiled artifact integrity verification failed.",
        )
    return artifact


@timed("artifact_response")
def _response(
    row: RowMapping | Mapping[str, Any], *, duplicate: bool | None = None
) -> LexicalRegistryCompilationResponse | LexicalRegistryCompilationCreationResponse:
    content = json.dumps(
        row["compiled_artifact"], sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    validator = (
        _validated_artifact
        if len(content.encode()) <= CACHE_CONTENT_BYTES
        else _validated_artifact.__wrapped__
    )
    # Models contain mutable nested lists/dicts. Never expose cached instances.
    artifact = validator(
        content,
        row["compiler_version"],
        row["artifact_schema_version"],
        row["compiled_semantic_digest"],
    ).model_copy(deep=True)
    values: dict[str, Any] = {
        "tenant_id": row["tenant_id"],
        "compilation_id": row["compilation_id"],
        "registry_id": row["registry_id"],
        "registry_revision": row["registry_revision"],
        "registry_semantic_digest": row["registry_semantic_digest"],
        "compiler_version": row["compiler_version"],
        "artifact_schema_version": row["artifact_schema_version"],
        "compiled_semantic_digest": row["compiled_semantic_digest"],
        "compiled_artifact": artifact,
        "principal_id": row["principal_id"],
        "source_id": row["source_id"],
        "request_id": row["request_id"],
        "created_at": row["created_at"],
    }
    if duplicate is None:
        return LexicalRegistryCompilationResponse(**values)
    return LexicalRegistryCompilationCreationResponse(**values, duplicate=duplicate)


def load_verified(
    connection: Connection, tenant: str, compilation_id: str
) -> tuple[RowMapping, CompiledLexicalRegistry]:
    """Load one exact compilation through the canonical typed integrity path."""
    row = (
        connection.execute(
            text("""SELECT * FROM platform.lexical_registry_compilation
              WHERE tenant_id=:tenant AND compilation_id=:compilation"""),
            {"tenant": tenant, "compilation": compilation_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AcceptanceError(404, "COMPILATION_NOT_FOUND", "Compilation was not found.")
    _verify_registry(connection, row)
    response = _response(row)
    return row, response.compiled_artifact


def create(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    revision: int,
    request: LexicalRegistryCompilationRequest,
    request_id: str,
) -> LexicalRegistryCompilationCreationResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_identity = (
            f"{len(context.tenant_id)}:{context.tenant_id}"
            f"{len(request.compilation_id)}:{request.compilation_id}"
        )
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
            {"identity": lock_identity},
        )
        params: dict[str, Any] = {
            "tenant": context.tenant_id,
            "compilation": request.compilation_id,
            "registry": registry_id,
            "revision": revision,
            "compiler": request.compiler_version,
        }
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_compilation
                  WHERE tenant_id=:tenant AND compilation_id=:compilation"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if (
                existing["registry_id"] != registry_id
                or existing["registry_revision"] != revision
                or (
                    "compiler_version" in request.model_fields_set
                    and existing["compiler_version"] != request.compiler_version
                )
            ):
                raise AcceptanceError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "Compilation identity already has different semantic inputs.",
                )
            _verify_registry(connection, existing)
            response = _response(existing, duplicate=True)
            assert isinstance(response, LexicalRegistryCompilationCreationResponse)
            return response

        registry_row = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_revision
                  WHERE tenant_id=:tenant AND registry_id=:registry AND revision=:revision"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if registry_row is None:
            raise AcceptanceError(
                404,
                "REGISTRY_REVISION_NOT_FOUND",
                "Lexical registry revision was not found.",
            )
        registry = reconstruct_normalized(registry_row)
        artifact = compile_registry(registry, request.compiler_version)
        artifact_digest = compiled_digest(artifact)
        created_at = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        assert isinstance(created_at, datetime)
        params.update(
            registry_digest=registry_row["semantic_digest"],
            artifact_schema=ARTIFACT_SCHEMA_VERSION,
            compiled_digest=artifact_digest,
            artifact=canonical_artifact(artifact),
            principal=claims.sub,
            source=claims.source_id,
            request=request_id,
            created=created_at,
        )
        row = (
            connection.execute(
                text("""INSERT INTO platform.lexical_registry_compilation
                  (tenant_id,compilation_id,registry_id,registry_revision,
                   registry_semantic_digest,compiler_version,artifact_schema_version,
                   compiled_semantic_digest,compiled_artifact,
                   principal_id,source_id,request_id,created_at)
                  VALUES (:tenant,:compilation,:registry,:revision,
                    :registry_digest,:compiler,:artifact_schema,
                    :compiled_digest,CAST(:artifact AS jsonb),
                    :principal,:source,:request,:created)
                  RETURNING *"""),
                params,
            )
            .mappings()
            .one()
        )
        response = _response(row, duplicate=False)
        assert isinstance(response, LexicalRegistryCompilationCreationResponse)
        return response


def read(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    revision: int,
    compilation_id: str,
) -> LexicalRegistryCompilationResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_compilation
                  WHERE tenant_id=:tenant AND registry_id=:registry
                    AND registry_revision=:revision AND compilation_id=:compilation"""),
                {
                    "tenant": context.tenant_id,
                    "registry": registry_id,
                    "revision": revision,
                    "compilation": compilation_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(
                404,
                "COMPILATION_NOT_FOUND",
                "Lexical registry compilation was not found.",
            )
        _verify_registry(connection, row)
        response = _response(row)
        assert isinstance(response, LexicalRegistryCompilationResponse)
        return response
