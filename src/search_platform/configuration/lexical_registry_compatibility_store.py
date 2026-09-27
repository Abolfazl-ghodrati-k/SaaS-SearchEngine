"""Transactional persistence for deterministic lexical compatibility analyses."""

import json
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, RowMapping, text

from search_platform.configuration.lexical_registry import digest
from search_platform.configuration.lexical_registry_compatibility import (
    ALGORITHM_VERSION,
    compare,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import (
    LexicalRegistryCompatibilityCreationResponse,
    LexicalRegistryCompatibilityDifference,
    LexicalRegistryCompatibilityRequest,
    LexicalRegistryCompatibilityResponse,
    NormalizedLexicalRegistry,
)
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def _normalized(row: RowMapping) -> NormalizedLexicalRegistry:
    value = NormalizedLexicalRegistry.model_validate(row["normalized_configuration"])
    if digest(value) != row["semantic_digest"]:
        raise AcceptanceError(
            500,
            "REGISTRY_INTEGRITY_FAILURE",
            "Stored lexical registry integrity verification failed.",
        )
    return value


def _response(
    row: RowMapping, *, duplicate: bool | None = None
) -> LexicalRegistryCompatibilityResponse | LexicalRegistryCompatibilityCreationResponse:
    if row["algorithm_version"] != ALGORITHM_VERSION:
        raise AcceptanceError(
            500,
            "COMPATIBILITY_ALGORITHM_UNSUPPORTED",
            "Stored compatibility analysis uses an unsupported algorithm version.",
        )
    differences = [
        LexicalRegistryCompatibilityDifference.model_validate(value) for value in row["differences"]
    ]
    values: dict[str, Any] = {
        "tenant_id": row["tenant_id"],
        "analysis_id": row["analysis_id"],
        "activation_id": row["activation_id"],
        "registry_id": row["registry_id"],
        "baseline_revision": row["baseline_revision"],
        "baseline_semantic_digest": row["baseline_semantic_digest"],
        "target_revision": row["target_revision"],
        "target_semantic_digest": row["target_semantic_digest"],
        "algorithm_version": row["algorithm_version"],
        "classification": row["classification"],
        "differences": differences,
        "principal_id": row["principal_id"],
        "source_id": row["source_id"],
        "request_id": row["request_id"],
        "created_at": row["created_at"],
    }
    if duplicate is None:
        return LexicalRegistryCompatibilityResponse(**values)
    return LexicalRegistryCompatibilityCreationResponse(**values, duplicate=duplicate)


def create(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    request: LexicalRegistryCompatibilityRequest,
    request_id: str,
) -> LexicalRegistryCompatibilityCreationResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_identity = (
            f"{len(context.tenant_id)}:{context.tenant_id}"
            f"{len(request.analysis_id)}:{request.analysis_id}"
        )
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
            {"identity": lock_identity},
        )
        params: dict[str, Any] = {
            "tenant": context.tenant_id,
            "analysis": request.analysis_id,
            "activation": activation_id,
            "registry": registry_id,
            "baseline_revision": request.baseline_revision,
            "algorithm": ALGORITHM_VERSION,
        }
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_compatibility_analysis
                  WHERE tenant_id=:tenant AND analysis_id=:analysis"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if (
                existing["registry_id"] != registry_id
                or existing["activation_id"] != activation_id
                or existing["baseline_revision"] != request.baseline_revision
                or existing["algorithm_version"] != ALGORITHM_VERSION
            ):
                raise AcceptanceError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "Analysis identity already has different semantic inputs.",
                )
            response = _response(existing, duplicate=True)
            assert isinstance(response, LexicalRegistryCompatibilityCreationResponse)
            return response

        activation = (
            connection.execute(
                text("""SELECT registry_revision
                  FROM platform.lexical_registry_activation_intent
                  WHERE tenant_id=:tenant AND registry_id=:registry
                    AND activation_id=:activation"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if activation is None:
            raise AcceptanceError(
                404,
                "ACTIVATION_INTENT_NOT_FOUND",
                "Lexical registry activation intent was not found.",
            )
        params["target_revision"] = activation["registry_revision"]
        target_row = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_revision
                  WHERE tenant_id=:tenant AND registry_id=:registry
                    AND revision=:target_revision"""),
                params,
            )
            .mappings()
            .one()
        )
        target = _normalized(target_row)
        baseline_row = None
        baseline = None
        if request.baseline_revision is not None:
            baseline_row = (
                connection.execute(
                    text("""SELECT * FROM platform.lexical_registry_revision
                      WHERE tenant_id=:tenant AND registry_id=:registry
                        AND revision=:baseline_revision"""),
                    params,
                )
                .mappings()
                .one_or_none()
            )
            if baseline_row is None:
                raise AcceptanceError(
                    404,
                    "REGISTRY_REVISION_NOT_FOUND",
                    "Baseline lexical registry revision was not found.",
                )
            baseline = _normalized(baseline_row)
        classification, differences = compare(baseline, target)
        created_at = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        assert isinstance(created_at, datetime)
        params.update(
            baseline_digest=(None if baseline_row is None else baseline_row["semantic_digest"]),
            target_digest=target_row["semantic_digest"],
            classification=classification,
            differences=json.dumps(
                [difference.model_dump(mode="json") for difference in differences],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ),
            principal=claims.sub,
            source=claims.source_id,
            request=request_id,
            created=created_at,
        )
        row = (
            connection.execute(
                text("""INSERT INTO platform.lexical_registry_compatibility_analysis
                  (tenant_id,analysis_id,activation_id,registry_id,
                   baseline_revision,baseline_semantic_digest,
                   target_revision,target_semantic_digest,algorithm_version,
                   classification,differences,principal_id,source_id,request_id,created_at)
                  VALUES (:tenant,:analysis,:activation,:registry,
                    :baseline_revision,:baseline_digest,
                    :target_revision,:target_digest,:algorithm,
                    :classification,CAST(:differences AS jsonb),
                    :principal,:source,:request,:created)
                  RETURNING *"""),
                params,
            )
            .mappings()
            .one()
        )
        response = _response(row, duplicate=False)
        assert isinstance(response, LexicalRegistryCompatibilityCreationResponse)
        return response


def read(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    analysis_id: str,
) -> LexicalRegistryCompatibilityResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_compatibility_analysis
                  WHERE tenant_id=:tenant AND registry_id=:registry
                    AND activation_id=:activation AND analysis_id=:analysis"""),
                {
                    "tenant": context.tenant_id,
                    "registry": registry_id,
                    "activation": activation_id,
                    "analysis": analysis_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(
                404,
                "COMPATIBILITY_ANALYSIS_NOT_FOUND",
                "Lexical registry compatibility analysis was not found.",
            )
        response = _response(row)
        assert isinstance(response, LexicalRegistryCompatibilityResponse)
        return response
