"""Leased execution of one generation's exact compiled OpenSearch contract."""

import logging
from collections.abc import Callable, Mapping
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.configuration import generation_construction
from search_platform.configuration.lexical_registry_compilation_store import load_verified
from search_platform.contracts.compiled_index_construction import CompiledIndexConstructionStatus
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.indexing.compiled_index import construction_body, contract_digest
from search_platform.indexing.generations import audit
from search_platform.indexing.store import lock_resource, lock_tenant
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.tenancy.authentication import Claims, authenticated_transaction

logger = logging.getLogger(__name__)

OWNED = """c.placement_bucket=:placement_bucket AND c.tenant_id=:tenant_id
  AND c.generation_id=:generation_id AND c.status='constructing'
  AND c.lease_token=:lease_token AND c.lease_until>clock_timestamp()"""


def _job(connection: Connection, tenant: str, generation_id: UUID) -> RowMapping | None:
    return (
        connection.execute(
            text("""SELECT * FROM platform.generation_index_construction
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": tenant, "generation": generation_id},
        )
        .mappings()
        .one_or_none()
    )


def _status(
    row: RowMapping | dict[str, Any], duplicate: bool = False
) -> CompiledIndexConstructionStatus:
    fields = CompiledIndexConstructionStatus.model_fields.keys() - {"duplicate"}
    return CompiledIndexConstructionStatus(
        **{field: row[field] for field in fields}, duplicate=duplicate
    )


def _load_artifact(
    connection: Connection, generation: RowMapping | dict[str, Any]
) -> CompiledLexicalRegistry:
    compilation, artifact = load_verified(
        connection, generation["tenant_id"], generation["compilation_id"]
    )
    return verify_artifact_binding(generation, compilation, artifact)


def verify_artifact_binding(
    generation: RowMapping | Mapping[str, Any],
    compilation: RowMapping | Mapping[str, Any],
    artifact: CompiledLexicalRegistry,
) -> CompiledLexicalRegistry:
    pairs = (
        ("registry_id", "registry_id"),
        ("target_registry_revision", "registry_revision"),
        ("target_registry_semantic_digest", "registry_semantic_digest"),
        ("compilation_id", "compilation_id"),
        ("compiler_version", "compiler_version"),
        ("artifact_schema_version", "artifact_schema_version"),
        ("compiled_semantic_digest", "compiled_semantic_digest"),
    )
    if (
        "analyzer_version" in generation
        and generation["analyzer_version"] != compilation["compiler_version"]
    ) or any(generation[left] != compilation[right] for left, right in pairs):
        raise AcceptanceError(
            500,
            "INDEX_CONSTRUCTION_PROVENANCE_FAILURE",
            "Generation-bound compilation provenance integrity failed.",
        )
    return artifact


def _verify_plan_binding(connection: Connection, generation: RowMapping | dict[str, Any]) -> None:
    plan = (
        connection.execute(
            text("""SELECT * FROM platform.generation_plan
              WHERE tenant_id=:tenant AND plan_id=:plan"""),
            {
                "tenant": generation["tenant_id"],
                "plan": generation["generation_plan_id"],
            },
        )
        .mappings()
        .one_or_none()
    )
    verify_plan_binding(generation, plan)


def verify_plan_binding(
    generation: RowMapping | Mapping[str, Any], plan: RowMapping | Mapping[str, Any] | None
) -> None:
    pairs = (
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
    if plan is None or any(generation[left] != plan[right] for left, right in pairs):
        raise AcceptanceError(
            500,
            "INDEX_CONSTRUCTION_PLAN_FAILURE",
            "Generation-plan binding integrity failed.",
        )


def _generation_for_plan(
    connection: Connection,
    tenant: str,
    registry_id: str,
    activation_id: str,
    plan_id: str,
) -> RowMapping:
    plan = generation_construction._plan(connection, tenant, registry_id, activation_id, plan_id)
    generation = generation_construction._generation(connection, tenant, plan_id)
    if generation is None:
        raise AcceptanceError(
            404, "GENERATION_CONSTRUCTION_NOT_FOUND", "Constructed generation was not found."
        )
    generation_construction._verify(generation, plan)
    return generation


def request(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
    request_id: str,
) -> CompiledIndexConstructionStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
            {"identity": f"compiled-index:{context.tenant_id}:{plan_id}"},
        )
        generation = _generation_for_plan(
            connection, context.tenant_id, registry_id, activation_id, plan_id
        )
        existing = _job(connection, context.tenant_id, generation["generation_id"])
        if existing is not None:
            artifact = _load_artifact(connection, generation)
            if existing["index_contract_digest"] != contract_digest(artifact):
                raise AcceptanceError(
                    500,
                    "INDEX_CONSTRUCTION_INTEGRITY_FAILURE",
                    "Stored index construction integrity failed.",
                )
            return _status(existing, True)
        if (
            generation["state"] != "creating"
            or generation["version"] != 1
            or generation["epoch"] != 1
            or generation["seed_cursor"] is not None
            or generation["seeding_complete"]
        ):
            raise AcceptanceError(
                409,
                "GENERATION_NOT_CONSTRUCTIBLE",
                "Generation is not an unexecuted plan-bound target.",
            )
        artifact = _load_artifact(connection, generation)
        digest = contract_digest(artifact)
        row = (
            connection.execute(
                text("""INSERT INTO platform.generation_index_construction
                  (placement_bucket,tenant_id,generation_id,generation_plan_id,
                   physical_index,generation_version,generation_epoch,compilation_id,
                   compiler_version,artifact_schema_version,compiled_semantic_digest,
                   index_contract_digest,requested_principal_id,requested_source_id,
                   requested_request_id)
                  VALUES (:placement_bucket,:tenant_id,:generation_id,:generation_plan_id,
                   :physical_index,:version,:epoch,:compilation_id,:compiler_version,
                   :artifact_schema_version,:compiled_semantic_digest,:contract_digest,
                   :principal,:source,:request) RETURNING *"""),
                {
                    **dict(generation),
                    "version": generation["version"],
                    "epoch": generation["epoch"],
                    "contract_digest": digest,
                    "principal": claims.sub,
                    "source": claims.source_id,
                    "request": request_id,
                },
            )
            .mappings()
            .one()
        )
        return _status(row)


def read(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    activation_id: str,
    plan_id: str,
) -> CompiledIndexConstructionStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        generation = _generation_for_plan(
            connection, context.tenant_id, registry_id, activation_id, plan_id
        )
        row = _job(connection, context.tenant_id, generation["generation_id"])
        if row is None:
            raise AcceptanceError(
                404,
                "INDEX_CONSTRUCTION_NOT_FOUND",
                "Compiled index construction was not found.",
            )
        artifact = _load_artifact(connection, generation)
        if row["index_contract_digest"] != contract_digest(artifact):
            raise AcceptanceError(
                500,
                "INDEX_CONSTRUCTION_INTEGRITY_FAILURE",
                "Stored index construction integrity failed.",
            )
        return _status(row)


def claim(engine: Engine, tenant: str, worker: str, lease: int = 30) -> dict[str, Any] | None:
    if not 1 <= lease <= 300:
        raise ValueError("Invalid lease duration")
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
                  SELECT placement_bucket,tenant_id,generation_id
                  FROM platform.generation_index_construction
                  WHERE tenant_id=:tenant AND ((status IN ('pending','retry_wait')
                    AND next_attempt_at<=clock_timestamp())
                    OR (status='constructing' AND lease_until<=clock_timestamp()))
                  ORDER BY next_attempt_at,requested_at,generation_id
                  FOR UPDATE SKIP LOCKED LIMIT 1)
                  UPDATE platform.generation_index_construction c
                  SET status='constructing',worker_id=:worker,lease_token=:token,
                    lease_until=clock_timestamp()+:lease*interval '1 second',
                    attempts=c.attempts+1,started_at=COALESCE(c.started_at,clock_timestamp()),
                    last_error_code=NULL
                  FROM candidate q WHERE (c.placement_bucket,c.tenant_id,c.generation_id)=
                    (q.placement_bucket,q.tenant_id,q.generation_id) RETURNING c.*"""),
                {"tenant": tenant, "worker": worker, "token": uuid4(), "lease": lease},
            )
            .mappings()
            .one_or_none()
        )
    return None if row is None else dict(row)


def _ownership(generation: RowMapping | dict[str, Any], digest: str) -> dict[str, str | int]:
    return {
        "tenant_id": str(generation["tenant_id"]),
        "generation_id": str(generation["generation_id"]),
        "generation_plan_id": str(generation["generation_plan_id"]),
        "registry_id": str(generation["registry_id"]),
        "activation_id": str(generation["activation_id"]),
        "target_registry_revision": int(generation["target_registry_revision"]),
        "target_registry_semantic_digest": str(generation["target_registry_semantic_digest"]),
        "compilation_id": str(generation["compilation_id"]),
        "compiler_version": str(generation["compiler_version"]),
        "artifact_schema_version": str(generation["artifact_schema_version"]),
        "compiled_semantic_digest": str(generation["compiled_semantic_digest"]),
        "index_contract_digest": digest,
    }


def _proof(engine: Engine, work: dict[str, Any]) -> tuple[dict[str, Any], CompiledLexicalRegistry]:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        return _proof_connection(connection, work)


def _proof_connection(
    connection: Connection, work: dict[str, Any]
) -> tuple[dict[str, Any], CompiledLexicalRegistry]:
    owned = connection.execute(
        text("SELECT 1 FROM platform.generation_index_construction c WHERE " + OWNED),
        work,
    ).scalar_one_or_none()
    generation = (
        connection.execute(
            text("""SELECT * FROM platform.search_generation
              WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id
                AND generation_id=:generation_id"""),
            work,
        )
        .mappings()
        .one_or_none()
    )
    if owned is None or generation is None:
        raise LeaseLost()
    if (
        generation["state"] != "creating"
        or generation["version"] != work["generation_version"]
        or generation["epoch"] != work["generation_epoch"]
        or any(
            generation[field] != work[field]
            for field in (
                "generation_plan_id",
                "physical_index",
                "compilation_id",
                "compiler_version",
                "artifact_schema_version",
                "compiled_semantic_digest",
            )
        )
    ):
        raise AcceptanceError(
            409, "GENERATION_FENCE_CHANGED", "Generation construction fence changed."
        )
    _verify_plan_binding(connection, generation)
    artifact = _load_artifact(connection, generation)
    if contract_digest(artifact) != work["index_contract_digest"]:
        raise AcceptanceError(
            500,
            "INDEX_CONSTRUCTION_INTEGRITY_FAILURE",
            "Stored index construction integrity failed.",
        )
    return dict(generation), artifact


def finish(
    engine: Engine,
    work: dict[str, Any],
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> None:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        _finish_connection(connection, work, checkpoint)


def _finish_connection(
    connection: Connection, work: dict[str, Any], checkpoint: Callable[[str], None] | None
) -> None:
    owned = connection.execute(
        text("SELECT 1 FROM platform.generation_index_construction c WHERE " + OWNED),
        work,
    ).scalar_one_or_none()
    if owned is None:
        raise LeaseLost()
    changed = connection.execute(
        text("""UPDATE platform.search_generation SET state='building',version=version+1
          WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id
            AND generation_id=:generation_id AND state='creating'
            AND version=:generation_version AND epoch=:generation_epoch RETURNING 1"""),
        work,
    ).scalar_one_or_none()
    if changed is None:
        raise LeaseLost()
    audit(
        connection,
        work["tenant_id"],
        UUID(str(work["generation_id"])),
        "compiled-indexer",
    )
    completed = connection.execute(
        text(
            """UPDATE platform.generation_index_construction c
          SET status='completed',verified_at=clock_timestamp(),completed_at=clock_timestamp(),
            worker_id=NULL,lease_token=NULL,lease_until=NULL,last_error_code=NULL
          WHERE """
            + OWNED
            + " RETURNING 1"
        ),
        work,
    ).scalar_one_or_none()
    if completed is None:
        raise LeaseLost()
    if checkpoint:
        checkpoint("before_commit")


def retry(engine: Engine, work: dict[str, Any], code: str, *, terminal: bool = False) -> bool:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        status = "failed" if terminal else "retry_wait"
        delay = min(300, 2 ** min(int(work["attempts"]), 8))
        changed = connection.execute(
            text(
                """UPDATE platform.generation_index_construction c
              SET status=:status,last_error_code=:code,
                next_attempt_at=clock_timestamp()+:delay*interval '1 second',
                completed_at=CASE WHEN :terminal THEN clock_timestamp() ELSE NULL END,
                worker_id=NULL,lease_token=NULL,lease_until=NULL
              WHERE """
                + OWNED
                + " RETURNING 1"
            ),
            {
                **work,
                "status": status,
                "code": code[:64],
                "delay": delay,
                "terminal": terminal,
            },
        ).scalar_one_or_none()
    return changed is not None


def process(
    engine: Engine,
    adapter: OpenSearch,
    work: dict[str, Any],
    *,
    after_create: Callable[[], None] | None = None,
    checkpoint: Callable[[str], None] | None = None,
) -> bool:
    try:
        with worker_transaction(engine, work["tenant_id"]) as connection:
            # Hold lifecycle and resource locks over creation, including its external
            # call. A paused obsolete creator cannot recreate a cleaned index.
            lock_tenant(connection, work["tenant_id"])
            lock_resource(connection, UUID(str(work["generation_id"])))
            owned = connection.execute(
                text(
                    "SELECT 1 FROM platform.generation_index_construction c WHERE "
                    + OWNED
                    + " FOR UPDATE"
                ),
                work,
            ).scalar_one_or_none()
            if owned is None:
                raise LeaseLost()
            generation, artifact = _proof_connection(connection, work)
            body = construction_body(
                artifact, _ownership(generation, work["index_contract_digest"])
            )
            adapter.create_compiled(work["physical_index"], body)
            if after_create:
                after_create()
            adapter.verify_compiled(work["physical_index"], body)
            _finish_connection(connection, work, checkpoint)
        return True
    except LeaseLost:
        logger.warning(
            "Index construction lease lost tenant=%s generation=%s",
            work["tenant_id"],
            work["generation_id"],
        )
        return False
    except EngineFailure as exc:
        logger.warning(
            "Index construction engine failure tenant=%s generation=%s code=%s terminal=%s",
            work["tenant_id"],
            work["generation_id"],
            exc.code,
            exc.terminal,
        )
        retry(engine, work, exc.code, terminal=exc.terminal)
        return False
    except AcceptanceError as exc:
        logger.warning(
            "Index construction contract failure tenant=%s generation=%s code=%s",
            work["tenant_id"],
            work["generation_id"],
            exc.error.code,
        )
        retry(engine, work, exc.error.code, terminal=True)
        return False
    except Exception as exc:
        logger.warning(
            "Index construction failed tenant=%s generation=%s exception=%s",
            work["tenant_id"],
            work["generation_id"],
            type(exc).__name__,
        )
        retry(engine, work, "INDEX_CONSTRUCTION_FAILED")
        return False
