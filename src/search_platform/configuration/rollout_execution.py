"""Recoverable customer deployment scheduling without storing customer bearer tokens."""

from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from search_platform.configuration import serving_baseline
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.serving_baseline import ServingBaselineRequest
from search_platform.indexing import automatic
from search_platform.infrastructure.local_provision import issue_token
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.tenancy.authentication import Claims, authenticated_transaction, verify_bearer


def baseline(engine: Engine, claims: Claims, work: dict[str, Any]) -> str | None:
    if work.get("baseline_generation") is None:
        return None
    identifier = automatic._identity(work, "baseline")
    with authenticated_transaction(engine, claims) as (connection, context):
        row = serving_baseline.current_generation(connection, context.tenant_id)
        if row is None or row["generation_id"] != work["baseline_generation"]:
            raise AcceptanceError(
                409, "ROLLOUT_SERVING_CHANGED", "Serving changed during deployment."
            )
        request = ServingBaselineRequest(
            baseline_id=identifier,
            generation_id=row["generation_id"],
            generation_version=row["version"],
            generation_epoch=row["epoch"],
        )
    serving_baseline.create(engine, claims, request, automatic._identity(work, "request"))
    return identifier


def finish(scheduler: Engine, work: dict[str, Any], error: str | None = None) -> None:
    with worker_transaction(scheduler, work["tenant_id"]) as connection:
        changed = connection.execute(
            text("""UPDATE platform.customer_search_rollout SET phase=:phase,
              generation_id=:generation_id,recovery_round=:recovery_round,
              catchup_id=:catchup_id,validation_id=:validation_id,
              activation_attempt_id=:activation_attempt_id,last_error_code=:error,
              lease_token=NULL,lease_until=NULL,updated_at=clock_timestamp(),
              next_attempt_at=clock_timestamp()+interval '2 seconds'
              WHERE tenant_id=:tenant_id AND rollout_id=:rollout_id AND lease_token=:lease_token
              AND lease_until>clock_timestamp() RETURNING rollout_id"""),
            {**work, "error": error},
        ).scalar_one_or_none()
        if changed is None:
            raise LeaseLost()


def tick(scheduler: Engine, engine: Engine, settings: Settings, tenant: str) -> bool:
    with worker_transaction(scheduler, tenant) as connection:
        row = (
            connection.execute(
                text("""UPDATE platform.customer_search_rollout SET lease_token=:lease,
              lease_until=clock_timestamp()+interval '60 seconds',attempts=attempts+1
              WHERE tenant_id=:tenant AND phase NOT IN ('ready','needs_attention')
              AND next_attempt_at<=clock_timestamp()
              AND (lease_until IS NULL OR lease_until<=clock_timestamp()) RETURNING *"""),
                {"tenant": tenant, "lease": uuid4()},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return False
        work = dict(row)
        source = (
            connection.execute(
                text("""SELECT principal_id,credential_version FROM platform.source_registration
              WHERE tenant_id=:tenant AND source_id=:source AND active"""),
                {"tenant": tenant, "source": work["source_id"]},
            )
            .mappings()
            .one_or_none()
        )
    try:
        if source is None:
            raise AcceptanceError(403, "SOURCE_INACTIVE", "Deployment source is inactive.")
        token = issue_token(
            settings,
            tenant,
            work["source_id"],
            source["principal_id"],
            source["credential_version"],
        )
        work["managed_rollout"] = True
        automatic.advance(engine, verify_bearer("Bearer " + token, settings), work)
        finish(scheduler, work)
    except AcceptanceError as exc:
        if exc.status < 500 and not exc.error.retryable:
            work["phase"] = "needs_attention"
        finish(scheduler, work, exc.error.code)
    except SQLAlchemyError:
        finish(scheduler, work, "DATABASE_UNAVAILABLE")
    except LeaseLost:
        raise
    except Exception:
        if work["attempts"] >= 10:
            work["phase"] = "needs_attention"
        finish(scheduler, work, "ROLLOUT_INTERNAL_ERROR")
    return True
