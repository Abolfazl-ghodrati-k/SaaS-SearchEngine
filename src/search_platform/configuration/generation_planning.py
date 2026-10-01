"""Immutable generation planning from exact current serving-aware evidence."""

from collections.abc import Callable
from typing import Any

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.configuration import serving_compatibility
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_planning import (
    GenerationPlanCreationResponse,
    GenerationPlanRequest,
    GenerationPlanResponse,
)
from search_platform.indexing.store import lock_tenant
from search_platform.tenancy.authentication import Claims, authenticated_transaction

PLANNING_POLICY_VERSION = "generation-planning/1.0"
TRANSITION = "construct_generation"


def _analysis(
    connection: Connection, tenant: str, registry_id: str, activation_id: str, analysis_id: str
) -> RowMapping:
    row = (
        connection.execute(
            text("""SELECT * FROM platform.serving_compatibility_analysis
      WHERE tenant_id=:tenant AND registry_id=:registry AND activation_id=:activation
        AND analysis_id=:analysis"""),
            {
                "tenant": tenant,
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
            "Serving-aware compatibility analysis was not found.",
        )
    return row


def _values(row: RowMapping) -> dict[str, Any]:
    return {
        "tenant_id": row["tenant_id"],
        "plan_id": row["plan_id"],
        "registry_id": row["registry_id"],
        "activation_id": row["activation_id"],
        "target_revision": row["target_revision"],
        "target_semantic_digest": row["target_semantic_digest"],
        "compilation_id": row["compilation_id"],
        "compiler_version": row["compiler_version"],
        "artifact_schema_version": row["artifact_schema_version"],
        "compiled_semantic_digest": row["compiled_semantic_digest"],
        "compatibility_analysis_id": row["compatibility_analysis_id"],
        "compatibility_algorithm_version": row["compatibility_algorithm_version"],
        "compatibility_classification": row["compatibility_classification"],
        "policy_reason": row["policy_reason"],
        "baseline_id": row["baseline_id"],
        "baseline_kind": row["baseline_kind"],
        "baseline_semantic_digest": row["baseline_semantic_digest"],
        "serving_history_count": row["serving_history_count"],
        "serving_fence": row["serving_fence"],
        "planning_policy_version": row["planning_policy_version"],
        "transition": row["transition"],
        "principal_id": row["principal_id"],
        "source_id": row["source_id"],
        "request_id": row["request_id"],
        "created_at": row["created_at"],
    }


def _verify(connection: Connection, row: RowMapping) -> None:
    evidence = _analysis(
        connection,
        row["tenant_id"],
        row["registry_id"],
        row["activation_id"],
        row["compatibility_analysis_id"],
    )
    serving_compatibility.compilation(connection, row["tenant_id"], row["compilation_id"])
    pairs = (
        ("registry_id", "registry_id"),
        ("activation_id", "activation_id"),
        ("target_revision", "target_revision"),
        ("target_semantic_digest", "target_semantic_digest"),
        ("compilation_id", "compilation_id"),
        ("compiler_version", "compiler_version"),
        ("artifact_schema_version", "artifact_schema_version"),
        ("compiled_semantic_digest", "compiled_semantic_digest"),
        ("baseline_id", "baseline_id"),
        ("baseline_kind", "baseline_kind"),
        ("baseline_semantic_digest", "baseline_semantic_digest"),
        ("serving_history_count", "serving_history_count"),
        ("serving_fence", "serving_fence"),
        ("compatibility_algorithm_version", "algorithm_version"),
        ("compatibility_classification", "classification"),
        ("policy_reason", "policy_reason"),
    )
    if (
        any(row[plan] != evidence[analysis] for plan, analysis in pairs)
        or row["planning_policy_version"] != PLANNING_POLICY_VERSION
        or row["transition"] != TRANSITION
    ):
        raise AcceptanceError(500, "PLAN_INTEGRITY_FAILURE", "Generation plan integrity failed.")


def _response(
    connection: Connection, row: RowMapping, *, duplicate: bool | None = None
) -> GenerationPlanResponse | GenerationPlanCreationResponse:
    _verify(connection, row)
    values = _values(row)
    if duplicate is None:
        return GenerationPlanResponse(**values)
    return GenerationPlanCreationResponse(**values, duplicate=duplicate)


def transition_for(classification: str) -> str:
    if classification not in ("initial_configuration", "rebuild_required"):
        raise AcceptanceError(
            409,
            "PLANNING_CLASSIFICATION_UNSUPPORTED",
            "Serving compatibility classification is not supported by planning policy 1.0.",
        )
    return TRANSITION


def create(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    request: GenerationPlanRequest,
    request_id: str,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> GenerationPlanCreationResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        params: dict[str, Any] = {
            "tenant": context.tenant_id,
            "plan": request.plan_id,
            "registry": registry_id,
            "activation": activation_id,
            "analysis": request.compatibility_analysis_id,
        }
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.generation_plan
          WHERE tenant_id=:tenant AND plan_id=:plan"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if (
                existing["registry_id"] != registry_id
                or existing["activation_id"] != activation_id
                or existing["compatibility_analysis_id"] != request.compatibility_analysis_id
            ):
                raise AcceptanceError(
                    409, "IDEMPOTENCY_CONFLICT", "Plan identity has different semantic inputs."
                )
            response = _response(connection, existing, duplicate=True)
            assert isinstance(response, GenerationPlanCreationResponse)
            return response
        evidence = _analysis(
            connection,
            context.tenant_id,
            registry_id,
            activation_id,
            request.compatibility_analysis_id,
        )
        compatibility = serving_compatibility.response(connection, evidence)
        if not compatibility.planning_eligible:
            raise AcceptanceError(
                409,
                "STALE_SERVING_COMPATIBILITY",
                "Serving compatibility evidence is no longer current.",
            )
        transition = transition_for(compatibility.classification)
        if checkpoint:
            checkpoint("before_insert")
        row = (
            connection.execute(
                text("""INSERT INTO platform.generation_plan
          (tenant_id,plan_id,registry_id,activation_id,target_revision,target_semantic_digest,
           compilation_id,compiler_version,artifact_schema_version,compiled_semantic_digest,
           compatibility_analysis_id,compatibility_algorithm_version,
           compatibility_classification,policy_reason,baseline_id,baseline_kind,
           baseline_semantic_digest,serving_history_count,serving_fence,
           planning_policy_version,transition,principal_id,source_id,request_id)
          VALUES (:tenant,:plan,:registry,:activation,:revision,:target_digest,
           :compilation,:compiler,:artifact_schema,:compiled_digest,:analysis,
           :algorithm,:classification,:reason,:baseline,:baseline_kind,
           :baseline_digest,:history_count,:fence,:policy,:transition,
           :principal,:source,:request)
          RETURNING *"""),
                {
                    **params,
                    "revision": evidence["target_revision"],
                    "target_digest": evidence["target_semantic_digest"],
                    "compilation": evidence["compilation_id"],
                    "compiler": evidence["compiler_version"],
                    "artifact_schema": evidence["artifact_schema_version"],
                    "compiled_digest": evidence["compiled_semantic_digest"],
                    "algorithm": evidence["algorithm_version"],
                    "classification": evidence["classification"],
                    "reason": evidence["policy_reason"],
                    "baseline": evidence["baseline_id"],
                    "baseline_kind": evidence["baseline_kind"],
                    "baseline_digest": evidence["baseline_semantic_digest"],
                    "history_count": evidence["serving_history_count"],
                    "fence": evidence["serving_fence"],
                    "policy": PLANNING_POLICY_VERSION,
                    "transition": transition,
                    "principal": claims.sub,
                    "source": claims.source_id,
                    "request": request_id,
                },
            )
            .mappings()
            .one()
        )
        response = _response(connection, row, duplicate=False)
        assert isinstance(response, GenerationPlanCreationResponse)
        return response


def read(
    engine: Engine, claims: Claims, registry_id: str, activation_id: str, plan_id: str
) -> GenerationPlanResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT * FROM platform.generation_plan
      WHERE tenant_id=:tenant AND registry_id=:registry AND activation_id=:activation
        AND plan_id=:plan"""),
                {
                    "tenant": context.tenant_id,
                    "registry": registry_id,
                    "activation": activation_id,
                    "plan": plan_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(
                404, "GENERATION_PLAN_NOT_FOUND", "Generation plan was not found."
            )
        response = _response(connection, row)
        assert isinstance(response, GenerationPlanResponse)
        return response
