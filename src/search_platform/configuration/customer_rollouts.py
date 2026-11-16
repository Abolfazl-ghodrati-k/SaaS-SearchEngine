"""Customer deployment requests: immutable inputs, serialized admission, recoverable work."""

import hashlib
import json
from typing import Any
from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import Engine, text

from search_platform.accounts.api import require_account
from search_platform.configuration import serving_baseline
from search_platform.configuration.contextual_facets import compile_policy
from search_platform.configuration.lexical_registry_compilation import (
    compile_registry,
    compiled_digest,
)
from search_platform.configuration.lexical_registry_store import reconstruct_normalized
from search_platform.contracts.contextual_facets import ContextualFacetPolicy
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import Contract, PositiveRevision
from search_platform.indexing import rebuild
from search_platform.indexing.store import lock_tenant
from search_platform.tenancy.authentication import Claims, authenticated_transaction


class FacetTemplate(ContextualFacetPolicy):
    compilation_id: str = "deployment"
    compiled_semantic_digest: str = "sha256:" + "0" * 64
    revision: PositiveRevision = 1


class RolloutRequest(Contract):
    rollout_id: UUID
    registry_id: str = Field(min_length=1, max_length=128)
    registry_revision: PositiveRevision
    facets: FacetTemplate


PUBLIC = """rollout_id,registry_id,registry_revision,phase,generation_id,
  baseline_generation,last_error_code,created_at,updated_at"""


def request(engine: Engine, claims: Claims, body: RolloutRequest) -> dict[str, Any]:
    digest = hashlib.sha256(
        json.dumps(body.model_dump(mode="json"), sort_keys=True).encode()
    ).hexdigest()
    with authenticated_transaction(engine, claims) as (connection, context):
        require_account(connection, claims)
        lock_tenant(connection, context.tenant_id)
        rebuild._require_controller(connection, context.tenant_id, claims.source_id)
        params = {"tenant": context.tenant_id, "id": body.rollout_id}
        existing = (
            connection.execute(
                text(
                    "SELECT * FROM platform.customer_search_rollout WHERE tenant_id=:tenant AND rollout_id=:id"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if existing["request_digest"] != digest or existing["source_id"] != claims.source_id:
                raise AcceptanceError(
                    409, "IDEMPOTENCY_CONFLICT", "Deployment has different inputs."
                )
            return {k: existing[k] for k in PUBLIC.replace("\n", "").replace(" ", "").split(",")}
        running = connection.execute(
            text("""SELECT 1 FROM platform.customer_search_rollout WHERE tenant_id=:tenant
              AND phase NOT IN ('ready','needs_attention')
              UNION ALL SELECT 1 FROM platform.automatic_index_setup WHERE tenant_id=:tenant
              AND phase NOT IN ('ready','needs_attention') LIMIT 1"""),
            params,
        ).first()
        if running:
            raise AcceptanceError(409, "ROLLOUT_IN_PROGRESS", "Wait for the current deployment.")
        registry = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_revision WHERE tenant_id=:tenant
              AND registry_id=:registry AND revision=:revision"""),
                {**params, "registry": body.registry_id, "revision": body.registry_revision},
            )
            .mappings()
            .one_or_none()
        )
        if registry is None:
            raise AcceptanceError(
                404, "REGISTRY_REVISION_NOT_FOUND", "Save the configuration first."
            )
        artifact = compile_registry(reconstruct_normalized(registry), "1.1")
        compile_policy(
            body.facets.model_copy(
                update={
                    "compiled_semantic_digest": compiled_digest(artifact),
                    "revision": 1,
                }
            ),
            artifact,
        )
        baseline = serving_baseline.current_generation(connection, context.tenant_id)
        row = (
            connection.execute(
                text(f"""INSERT INTO platform.customer_search_rollout
              (tenant_id,rollout_id,setup_id,source_id,registry_id,registry_revision,
               facet_policy,request_digest,baseline_generation)
              VALUES(:tenant,:id,:setup,:source,:registry,:revision,CAST(:facets AS jsonb),:digest,:baseline)
              RETURNING {PUBLIC}"""),
                {
                    **params,
                    "setup": uuid4(),
                    "source": claims.source_id,
                    "registry": body.registry_id,
                    "revision": body.registry_revision,
                    "facets": body.facets.model_dump_json(),
                    "digest": digest,
                    "baseline": None if baseline is None else baseline["generation_id"],
                },
            )
            .mappings()
            .one()
        )
        return dict(row)


def latest(engine: Engine, claims: Claims) -> dict[str, Any]:
    with authenticated_transaction(engine, claims) as (connection, context):
        require_account(connection, claims)
        row = (
            connection.execute(
                text(f"""SELECT {PUBLIC} FROM platform.customer_search_rollout
              WHERE tenant_id=:tenant ORDER BY created_at DESC LIMIT 1"""),
                {"tenant": context.tenant_id},
            )
            .mappings()
            .one_or_none()
        )
        return {"rollout": None if row is None else dict(row)}
