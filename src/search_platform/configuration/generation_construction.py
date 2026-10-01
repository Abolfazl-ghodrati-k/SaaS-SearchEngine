"""Transactional construction of one plan-bound generation identity."""

from collections.abc import Callable
from uuid import uuid4

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.configuration import generation_planning
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_planning import (
    GenerationConstructionCreationResponse,
    GenerationConstructionResponse,
)
from search_platform.indexing.document import index_name
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def _plan(
    connection: Connection,
    tenant: str,
    registry_id: str,
    activation_id: str,
    plan_id: str,
) -> RowMapping:
    row = (
        connection.execute(
            text("""SELECT * FROM platform.generation_plan
          WHERE tenant_id=:tenant AND registry_id=:registry
            AND activation_id=:activation AND plan_id=:plan"""),
            {
                "tenant": tenant,
                "registry": registry_id,
                "activation": activation_id,
                "plan": plan_id,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AcceptanceError(404, "GENERATION_PLAN_NOT_FOUND", "Generation plan was not found.")
    generation_planning._verify(connection, row)
    return row


def _generation(connection: Connection, tenant: str, plan_id: str) -> RowMapping | None:
    return (
        connection.execute(
            text("""SELECT * FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_plan_id=:plan"""),
            {"tenant": tenant, "plan": plan_id},
        )
        .mappings()
        .one_or_none()
    )


def _verify(row: RowMapping, plan: RowMapping) -> None:
    pairs = (
        ("generation_plan_id", "plan_id"),
        ("registry_id", "registry_id"),
        ("activation_id", "activation_id"),
        ("target_registry_revision", "target_revision"),
        ("target_registry_semantic_digest", "target_semantic_digest"),
        ("compilation_id", "compilation_id"),
        ("compiler_version", "compiler_version"),
        ("artifact_schema_version", "artifact_schema_version"),
        ("compiled_semantic_digest", "compiled_semantic_digest"),
        ("planning_policy_version", "planning_policy_version"),
        ("planned_transition", "transition"),
    )
    if row["tenant_id"] != plan["tenant_id"] or any(
        row[generation] != plan[planned] for generation, planned in pairs
    ):
        raise AcceptanceError(
            500,
            "GENERATION_CONSTRUCTION_INTEGRITY_FAILURE",
            "Generation construction provenance integrity failed.",
        )


def _response(
    row: RowMapping, *, duplicate: bool | None = None
) -> GenerationConstructionResponse | GenerationConstructionCreationResponse:
    values = {
        "tenant_id": row["tenant_id"],
        "generation_id": row["generation_id"],
        "generation_plan_id": row["generation_plan_id"],
        "registry_id": row["registry_id"],
        "activation_id": row["activation_id"],
        "target_registry_revision": row["target_registry_revision"],
        "target_registry_semantic_digest": row["target_registry_semantic_digest"],
        "compilation_id": row["compilation_id"],
        "compiler_version": row["compiler_version"],
        "artifact_schema_version": row["artifact_schema_version"],
        "compiled_semantic_digest": row["compiled_semantic_digest"],
        "planning_policy_version": row["planning_policy_version"],
        "planned_transition": row["planned_transition"],
        "physical_index": row["physical_index"],
        "schema_version": row["schema_version"],
        "state": row["state"],
        "version": row["version"],
        "epoch": row["epoch"],
        "principal_id": row["construction_principal_id"],
        "source_id": row["construction_source_id"],
        "request_id": row["construction_request_id"],
        "created_at": row["created_at"],
    }
    if duplicate is None:
        return GenerationConstructionResponse(**values)
    return GenerationConstructionCreationResponse(**values, duplicate=duplicate)


def create(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
    request_id: str,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> GenerationConstructionCreationResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        # The immutable plan identity is the idempotency and concurrency boundary.
        # A plan-scoped transaction advisory lock avoids granting UPDATE on immutable plans.
        # Construction deliberately avoids the broader lifecycle serialization domain.
        lock_identity = (
            f"generation-construction:{len(context.tenant_id)}:{context.tenant_id}:"
            f"{len(plan_id)}:{plan_id}"
        )
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
            {"identity": lock_identity},
        )
        plan = _plan(
            connection,
            context.tenant_id,
            registry_id,
            activation_id,
            plan_id,
        )
        existing = _generation(connection, context.tenant_id, plan_id)
        if existing is not None:
            _verify(existing, plan)
            response = _response(existing, duplicate=True)
            assert isinstance(response, GenerationConstructionCreationResponse)
            return response

        generation_id = uuid4()
        bucket = connection.execute(
            text("SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:tenant"),
            {"tenant": context.tenant_id},
        ).scalar_one()
        row = (
            connection.execute(
                text("""INSERT INTO platform.search_generation
          (placement_bucket,tenant_id,generation_id,physical_index,generation_plan_id,
           registry_id,activation_id,target_registry_revision,target_registry_semantic_digest,
           compilation_id,compiler_version,artifact_schema_version,compiled_semantic_digest,
           planning_policy_version,planned_transition,construction_principal_id,
           construction_source_id,construction_request_id)
          VALUES (:bucket,:tenant,:generation,:physical,:plan,:registry,:activation,
           :revision,:target_digest,:compilation,:compiler,:artifact_schema,:compiled_digest,
           :policy,:transition,:principal,:source,:request)
          RETURNING *"""),
                {
                    "bucket": bucket,
                    "tenant": context.tenant_id,
                    "generation": generation_id,
                    "physical": index_name(generation_id),
                    "plan": plan["plan_id"],
                    "registry": plan["registry_id"],
                    "activation": plan["activation_id"],
                    "revision": plan["target_revision"],
                    "target_digest": plan["target_semantic_digest"],
                    "compilation": plan["compilation_id"],
                    "compiler": plan["compiler_version"],
                    "artifact_schema": plan["artifact_schema_version"],
                    "compiled_digest": plan["compiled_semantic_digest"],
                    "policy": plan["planning_policy_version"],
                    "transition": plan["transition"],
                    "principal": claims.sub,
                    "source": claims.source_id,
                    "request": request_id,
                },
            )
            .mappings()
            .one()
        )
        _verify(row, plan)
        if checkpoint:
            checkpoint("after_insert")
        response = _response(row, duplicate=False)
        assert isinstance(response, GenerationConstructionCreationResponse)
        return response


def read(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
) -> GenerationConstructionResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        plan = _plan(connection, context.tenant_id, registry_id, activation_id, plan_id)
        row = _generation(connection, context.tenant_id, plan_id)
        if row is None:
            raise AcceptanceError(
                404,
                "GENERATION_CONSTRUCTION_NOT_FOUND",
                "Constructed generation was not found.",
            )
        _verify(row, plan)
        response = _response(row)
        assert isinstance(response, GenerationConstructionResponse)
        return response
