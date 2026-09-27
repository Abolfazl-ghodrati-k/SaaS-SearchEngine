"""Serving-aware compatibility policy and immutable evidence, independent of planning."""

from typing import Any

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.configuration.lexical_registry_compilation_store import (
    _response as compilation_response,
)
from search_platform.configuration.lexical_registry_compilation_store import (
    _verify_registry as verify_compilation_registry,
)
from search_platform.configuration.serving_baseline import (
    current_generation,
    is_current,
    resolve,
    serving_fence,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.serving_baseline import (
    ServingCompatibilityCreationResponse,
    ServingCompatibilityRequest,
    ServingCompatibilityResponse,
)
from search_platform.indexing.store import lock_tenant
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def compilation(connection: Connection, tenant: str, identifier: str) -> RowMapping:
    row = (
        connection.execute(
            text("""SELECT * FROM platform.lexical_registry_compilation
      WHERE tenant_id=:tenant AND compilation_id=:id"""),
            {"tenant": tenant, "id": identifier},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AcceptanceError(404, "COMPILATION_NOT_FOUND", "Compilation was not found.")
    verify_compilation_registry(connection, row)
    compilation_response(row)
    return row


def response(connection: Connection, row: RowMapping) -> ServingCompatibilityResponse:
    target = compilation(connection, row["tenant_id"], row["compilation_id"])
    pairs = (
        ("registry_id", "registry_id"),
        ("target_revision", "registry_revision"),
        ("target_semantic_digest", "registry_semantic_digest"),
        ("compiler_version", "compiler_version"),
        ("artifact_schema_version", "artifact_schema_version"),
        ("compiled_semantic_digest", "compiled_semantic_digest"),
    )
    if any(row[left] != target[right] for left, right in pairs):
        raise AcceptanceError(
            500, "ANALYSIS_INTEGRITY_FAILURE", "Analysis target integrity failed."
        )
    fence, _ = serving_fence(connection, row["tenant_id"])
    eligible = fence == row["serving_fence"]
    if row["baseline_id"] is not None:
        baseline = resolve(connection, row["tenant_id"], row["baseline_id"])
        if (
            baseline["baseline_semantic_digest"] != row["baseline_semantic_digest"]
            or baseline["kind"] != row["baseline_kind"]
        ):
            raise AcceptanceError(
                500, "ANALYSIS_INTEGRITY_FAILURE", "Analysis baseline integrity failed."
            )
        eligible = eligible and is_current(connection, baseline)
    keys = ServingCompatibilityResponse.model_fields.keys() - {"planning_eligible"}
    return ServingCompatibilityResponse(
        **{key: row[key] for key in keys}, planning_eligible=eligible
    )


def create(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    request: ServingCompatibilityRequest,
    request_id: str,
) -> ServingCompatibilityCreationResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        params: dict[str, Any] = {
            **request.model_dump(),
            "tenant": context.tenant_id,
            "registry": registry_id,
            "activation": activation_id,
        }
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.serving_compatibility_analysis
          WHERE tenant_id=:tenant AND analysis_id=:analysis_id"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if (
                existing["registry_id"] != registry_id
                or existing["activation_id"] != activation_id
                or any(existing[key] != value for key, value in request.model_dump().items())
            ):
                raise AcceptanceError(
                    409, "IDEMPOTENCY_CONFLICT", "Analysis identity has different inputs."
                )
            return ServingCompatibilityCreationResponse(
                **response(connection, existing).model_dump(), duplicate=True
            )
        activation = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_activation_intent
          WHERE tenant_id=:tenant AND registry_id=:registry AND activation_id=:activation"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if activation is None:
            raise AcceptanceError(
                404, "ACTIVATION_INTENT_NOT_FOUND", "Activation intent was not found."
            )
        target = compilation(connection, context.tenant_id, request.compilation_id)
        if (
            target["registry_id"] != registry_id
            or target["registry_revision"] != activation["registry_revision"]
        ):
            raise AcceptanceError(
                409,
                "COMPILATION_TARGET_MISMATCH",
                "Compilation does not match the activation target.",
            )
        baseline = None
        if request.baseline_id is not None:
            baseline = resolve(connection, context.tenant_id, request.baseline_id)
            if not is_current(connection, baseline):
                raise AcceptanceError(
                    409, "STALE_SERVING_BASELINE", "Serving baseline is no longer current."
                )
        elif current_generation(connection, context.tenant_id) is not None:
            raise AcceptanceError(
                409, "SERVING_BASELINE_REQUIRED", "An exact serving baseline is required."
            )
        fence, history_count = serving_fence(connection, context.tenant_id)
        # Deliberately conservative: never reinterpret the legacy contract as a
        # registry revision or declare query equivalence with a compiled target.
        params.update(
            revision=target["registry_revision"],
            target_digest=target["registry_semantic_digest"],
            compiler=target["compiler_version"],
            artifact_schema=target["artifact_schema_version"],
            compiled_digest=target["compiled_semantic_digest"],
            kind="bootstrap" if baseline is None else baseline["kind"],
            baseline_digest=None if baseline is None else baseline["baseline_semantic_digest"],
            fence=fence,
            history_count=history_count,
            classification="initial_configuration" if baseline is None else "rebuild_required",
            reason="no_serving_generation"
            if baseline is None
            else "legacy_requires_reconstruction",
            principal=claims.sub,
            source=claims.source_id,
            request=request_id,
        )
        row = (
            connection.execute(
                text("""INSERT INTO platform.serving_compatibility_analysis
          (tenant_id,analysis_id,activation_id,registry_id,target_revision,target_semantic_digest,
           compilation_id,compiler_version,artifact_schema_version,compiled_semantic_digest,
           baseline_id,baseline_kind,baseline_semantic_digest,serving_fence,serving_history_count,
           classification,policy_reason,principal_id,source_id,request_id)
          VALUES (:tenant,:analysis_id,:activation,:registry,:revision,:target_digest,
           :compilation_id,:compiler,:artifact_schema,:compiled_digest,:baseline_id,:kind,
           :baseline_digest,:fence,:history_count,:classification,:reason,:principal,:source,:request)
          RETURNING *"""),
                params,
            )
            .mappings()
            .one()
        )
        return ServingCompatibilityCreationResponse(
            **response(connection, row).model_dump(), duplicate=False
        )


def read(
    engine: Engine, claims: Claims, registry_id: str, activation_id: str, analysis_id: str
) -> ServingCompatibilityResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        row = (
            connection.execute(
                text("""SELECT * FROM platform.serving_compatibility_analysis
          WHERE tenant_id=:tenant AND registry_id=:registry AND activation_id=:activation
          AND analysis_id=:analysis"""),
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
                404, "COMPATIBILITY_ANALYSIS_NOT_FOUND", "Analysis was not found."
            )
        return response(connection, row)
