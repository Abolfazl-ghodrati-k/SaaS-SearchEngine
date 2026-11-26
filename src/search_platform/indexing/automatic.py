"""Recoverable automatic first-index setup using the existing fenced lifecycle.

The canonical catalog is the durable discovery signal. Each immutable request ID
is derived from a persisted setup identity, so losing a response or restarting
between stages replays the same operation. Catalog updates after activation use
the ordinary projection/index/visibility pipeline, without rebuilding the index.
"""

from typing import Any
from uuid import UUID, uuid4, uuid5

from sqlalchemy import Engine, text

from search_platform.configuration import (
    compiled_index_construction,
    contextual_facets_store,
    generation_construction,
    generation_planning,
    lexical_registry_activation_store,
    lexical_registry_compilation_store,
    lexical_registry_store,
    serving_compatibility,
)
from search_platform.contracts.contextual_facets import PolicyPublication
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_planning import GenerationPlanRequest
from search_platform.contracts.lexical_registry import (
    LexicalRegistryActivationRequest,
    LexicalRegistryCandidate,
    LexicalRegistryCompilationRequest,
    LexicalRegistryPublicationRequest,
)
from search_platform.contracts.serving_baseline import ServingCompatibilityRequest
from search_platform.indexing import catchup, plan_activation, rebuild, validation
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.tenancy.authentication import Claims, authenticated_transaction

DEFAULT_REGISTRY = "platform-default-v1"
WAITING = {
    "pending",
    "retry_wait",
    "constructing",
    "rebuilding",
    "catching_up",
    "validating",
    "activating",
}


def default_configuration() -> LexicalRegistryCandidate:
    return LexicalRegistryCandidate.model_validate(
        {
            "schema_version": "1.0",
            "registry_id": DEFAULT_REGISTRY,
            "revision": 1,
            "surface": "catalog",
            "replicas": 0,
            "fields": [
                {"name": "title", "path": "title", "type": "text", "searchable": True, "weight": 2},
                {
                    "name": "identifier",
                    "path": "item_id",
                    "type": "keyword",
                    "filterable": True,
                    "sortable": True,
                },
            ],
            "pagination": {"mode": "cursor", "default_size": 20, "maximum_size": 100},
        }
    )


def discover(engine: Engine, tenant: str) -> None:
    """Discover committed items only; defer bootstrap during a live managed import.

    This runs as the same trusted worker role as canonical import scheduling.
    Never mint a principal or register a source; use the lifecycle owner's live
    registration, and reauthenticate it for each stage.
    """
    with worker_transaction(engine, tenant) as connection:
        connection.execute(
            text("""INSERT INTO platform.automatic_index_setup
          (tenant_id,setup_id,source_id)
          SELECT :tenant,:setup,s.source_id FROM platform.ownership_scope s
          JOIN platform.source_registration r USING(tenant_id,source_id)
          WHERE s.tenant_id=:tenant AND s.entity_type='item' AND s.domain='metadata'
            AND s.lifecycle_allowed AND r.active
            AND EXISTS(SELECT FROM platform.canonical_item WHERE tenant_id=:tenant)
            AND NOT EXISTS(SELECT FROM platform.search_generation
              WHERE tenant_id=:tenant AND state IN ('active','creating','building'))
            AND NOT platform.automatic_import_busy(:tenant)
            AND NOT EXISTS(SELECT FROM platform.customer_search_rollout WHERE tenant_id=:tenant
              AND phase NOT IN ('ready','needs_attention'))
          ORDER BY s.source_id LIMIT 1 ON CONFLICT(tenant_id) DO NOTHING"""),
            {"tenant": tenant, "setup": uuid4()},
        )


def claim(engine: Engine, tenant: str) -> dict[str, Any] | None:
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""UPDATE platform.automatic_index_setup
          SET lease_token=:token,lease_until=clock_timestamp()+interval '60 seconds',
              attempts=attempts+1
          WHERE tenant_id=:tenant AND phase NOT IN ('ready','needs_attention')
            AND next_attempt_at<=clock_timestamp()
            AND (lease_until IS NULL OR lease_until<=clock_timestamp())
          RETURNING *"""),
                {"tenant": tenant, "token": uuid4()},
            )
            .mappings()
            .one_or_none()
        )
        return None if row is None else dict(row)


def finish(
    engine: Engine, work: dict[str, Any], *, error: str | None = None, retry: bool = False
) -> None:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        changed = connection.execute(
            text("""UPDATE platform.automatic_index_setup SET
          phase=:phase,registry_id=:registry_id,registry_revision=:registry_revision,
          generation_id=:generation_id,recovery_round=:recovery_round,
          catchup_id=:catchup_id,validation_id=:validation_id,
          activation_attempt_id=:activation_attempt_id,last_error_code=:error,
          lease_token=NULL,lease_until=NULL,updated_at=clock_timestamp(),
          next_attempt_at=clock_timestamp()+:delay*interval '1 second'
          WHERE tenant_id=:tenant_id AND lease_token=:lease_token
            AND lease_until>clock_timestamp() RETURNING tenant_id"""),
            {
                **work,
                "error": error,
                "delay": min(60, 2 ** min(work["attempts"], 6)) if retry else 1,
            },
        ).scalar_one_or_none()
        if changed is None:
            raise LeaseLost()


def _identity(work: dict[str, Any], kind: str) -> str:
    return f"auto-{work['setup_id']}-{kind}"


def _attempt(work: dict[str, Any], kind: str) -> UUID:
    return uuid5(UUID(str(work["setup_id"])), f"{kind}-{work['recovery_round']}")


def advance(engine: Engine, claims: Claims, work: dict[str, Any]) -> None:
    """Advance a bounded stage. Underlying operations enforce tenant/fence authority."""
    phase = work["phase"]
    request = _identity(work, "request")
    registry = work["registry_id"]
    activation = _identity(work, "activation")
    compilation_id = _identity(work, "compilation")
    plan = _identity(work, "plan")
    with authenticated_transaction(engine, claims) as (connection, _):
        # A revoked/transferred lifecycle scope must stop automation as well.
        rebuild._require_controller(connection, claims.tenant_id, claims.source_id)
        active = connection.execute(
            text("""SELECT generation_id FROM platform.search_generation
          WHERE tenant_id=:tenant AND state='active'"""),
            {"tenant": claims.tenant_id},
        ).scalar_one_or_none()
    if active is not None:
        if work.get("managed_rollout") and active not in (
            work.get("baseline_generation"),
            work["generation_id"],
        ):
            raise AcceptanceError(
                409, "ROLLOUT_SERVING_CHANGED", "Serving changed during deployment."
            )
    if active is not None and (not work.get("managed_rollout") or active == work["generation_id"]):
        if work["generation_id"] is not None and active != work["generation_id"]:
            raise AcceptanceError(
                409,
                "AUTOMATIC_SETUP_SERVING_CHANGED",
                "Another generation became active; inspect setup status.",
            )
        work.update(phase="ready", generation_id=active)
        return

    if phase == "configuration":
        with authenticated_transaction(engine, claims) as (connection, _):
            heads = (
                connection.execute(
                    text("""SELECT registry_id,revision FROM
              platform.lexical_registry_head WHERE tenant_id=:tenant
              ORDER BY registry_id LIMIT 2"""),
                    {"tenant": claims.tenant_id},
                )
                .mappings()
                .all()
            )
        if len(heads) > 1:
            raise AcceptanceError(
                409,
                "AUTOMATIC_SETUP_CONFIG_AMBIGUOUS",
                "Choose one search configuration before setup.",
            )
        if heads:
            work.update(registry_id=heads[0]["registry_id"], registry_revision=heads[0]["revision"])
        else:
            lexical_registry_store.publish(
                engine,
                claims,
                DEFAULT_REGISTRY,
                LexicalRegistryPublicationRequest(
                    publication_id=_identity(work, "default"),
                    expected_head_revision=None,
                    candidate=default_configuration(),
                ),
                request,
            )
            work.update(registry_id=DEFAULT_REGISTRY, registry_revision=1)
        work["phase"] = "compilation"
    elif phase == "compilation":
        compilation = lexical_registry_compilation_store.create(
            engine,
            claims,
            registry,
            work["registry_revision"],
            LexicalRegistryCompilationRequest(
                compilation_id=compilation_id, compiler_version="1.1"
            ),
            request,
        )
        # An empty facet policy makes ordinary v2 title search available without
        # inventing categorical values or overriding a customer facet policy.
        contextual_facets_store.publish(
            engine,
            claims,
            PolicyPublication.model_validate(
                {
                    "publication_id": _identity(work, "facets"),
                    "expected_head_revision": None,
                    "candidate": {
                        "schema_version": "1.0",
                        **work.get("facet_policy", {}),
                        "compilation_id": compilation_id,
                        "compiled_semantic_digest": compilation.compiled_semantic_digest,
                        "revision": 1,
                        "global_facets": work.get("facet_policy", {}).get("global_facets", []),
                        "default_global_facets": work.get("facet_policy", {}).get(
                            "default_global_facets", []
                        ),
                    },
                }
            ),
            request,
        )
        work["phase"] = "planning"
    elif phase == "planning":
        from search_platform.configuration.rollout_execution import baseline

        lexical_registry_activation_store.create(
            engine,
            claims,
            registry,
            LexicalRegistryActivationRequest(
                activation_id=activation, registry_revision=work["registry_revision"]
            ),
            request,
        )
        serving_compatibility.create(
            engine,
            claims,
            registry,
            activation,
            ServingCompatibilityRequest(
                analysis_id=_identity(work, "analysis"),
                baseline_id=baseline(engine, claims, work) if work.get("managed_rollout") else None,
                compilation_id=compilation_id,
            ),
            request,
        )
        generation_planning.create(
            engine,
            claims,
            registry,
            activation,
            GenerationPlanRequest(
                plan_id=plan, compatibility_analysis_id=_identity(work, "analysis")
            ),
            request,
        )
        work["phase"] = "construction"
    elif phase == "construction":
        generation = generation_construction.create(
            engine, claims, registry, activation, plan, request
        )
        work.update(generation_id=generation.generation_id, phase="index")
    elif phase == "index":
        result = compiled_index_construction.request(
            engine, claims, registry, activation, plan, request
        )
        _progress(work, result.status, "completed", "rebuild", result.last_error_code)
    elif phase == "rebuild":
        result_rebuild = rebuild.request_plan(engine, claims, registry, activation, plan, request)
        _progress(work, result_rebuild.status, "rebuilt", "catchup", result_rebuild.last_error_code)
    elif phase == "catchup":
        identifier = _attempt(work, "catchup")
        result_catchup = catchup.request_plan(
            engine,
            claims,
            registry,
            activation,
            plan,
            request,
            catchup_id=identifier,
            supersedes_id=work["catchup_id"],
        )
        if result_catchup.status == "caught_up":
            work.update(catchup_id=identifier, phase="validation")
        else:
            _progress(
                work,
                result_catchup.status,
                "caught_up",
                "validation",
                result_catchup.last_error_code,
            )
    elif phase == "validation":
        identifier = _attempt(work, "validation")
        result_validation = validation.request_plan(
            engine,
            claims,
            registry,
            activation,
            plan,
            request,
            validation_id=identifier,
            supersedes_id=work["validation_id"],
            catchup_id=work["catchup_id"],
        )
        if result_validation.status == "stale":
            work["validation_id"] = identifier
            _recover(work)
        elif result_validation.status == "validated":
            work.update(validation_id=identifier, phase="activation")
        else:
            _progress(
                work,
                result_validation.status,
                "validated",
                "activation",
                result_validation.last_error_code,
            )
    elif phase == "activation":
        identifier = _attempt(work, "activation")
        try:
            result_activation = plan_activation.request(
                engine,
                claims,
                registry,
                activation,
                plan,
                request,
                generation_activation_id=identifier,
                supersedes_id=work["activation_attempt_id"],
                validation_id=work["validation_id"],
            )
        except AcceptanceError as exc:
            if exc.error.code != "GENERATION_VALIDATION_STALE":
                raise
            _recover(work)
            return
        if result_activation.status == "invalidated" and result_activation.last_error_code in (
            "ACTIVATION_ORDINARY_DRIFT",
            "GENERATION_VALIDATION_STALE",
        ):
            work["activation_attempt_id"] = identifier
            _recover(work)
        else:
            _progress(
                work, result_activation.status, "active", "ready", result_activation.last_error_code
            )


def _recover(work: dict[str, Any]) -> None:
    if work["recovery_round"] >= 20:
        raise AcceptanceError(
            409,
            "AUTOMATIC_SETUP_BUSY_CATALOG",
            "Catalog kept changing during activation; retry after import settles.",
        )
    work["recovery_round"] += 1
    work["phase"] = "catchup"


def _progress(
    work: dict[str, Any], status: str, completed: str, following: str, code: str | None
) -> None:
    if status == completed:
        work["phase"] = following
    elif status not in WAITING:
        raise AcceptanceError(
            409,
            code or "AUTOMATIC_SETUP_STAGE_FAILED",
            "Automatic setup needs attention; previous search state is preserved.",
        )
