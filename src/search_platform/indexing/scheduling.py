"""Tenant-scoped readiness hints; durable claims remain the authority."""

from sqlalchemy import Engine, text

from search_platform.projection.store import worker_transaction

# Every lifecycle claim uses the same due/retry or expired-lease shape.
LIFECYCLES = (
    ("generation_index_construction", "constructing"),
    ("generation_rebuild", "rebuilding"),
    ("generation_catchup", "catching_up"),
    ("generation_validation", "validating"),
    ("plan_generation_activation", "activating"),
    ("generation_rollback", "rolling_back"),
    ("generation_cleanup", "cleaning"),
)


def runnable(engine: Engine, tenant: str) -> bool:
    predicates = [
        """EXISTS(SELECT FROM platform.search_generation g WHERE g.tenant_id=:tenant
          AND g.generation_plan_id IS NULL AND (g.state='creating' OR
            (g.state='building' AND NOT g.seeding_complete AND NOT EXISTS
              (SELECT FROM platform.generation_rebuild r
               WHERE r.tenant_id=g.tenant_id AND r.generation_id=g.generation_id))))"""
    ]
    for table, processing in LIFECYCLES:
        predicates.append(f"""EXISTS(SELECT FROM platform.{table} WHERE tenant_id=:tenant
          AND ((status IN ('pending','retry_wait') AND next_attempt_at<=clock_timestamp())
            OR (status='{processing}' AND lease_until<=clock_timestamp())))""")
    for table in ("index_work", "visibility_work"):
        # Separate the disjoint states so each existence probe can use its
        # existing partial index instead of scanning completed work history.
        predicates.append(f"""EXISTS(SELECT FROM platform.{table} WHERE tenant_id=:tenant
          AND state IN ('pending','retry_wait') AND next_attempt_at<=clock_timestamp())""")
        predicates.append(f"""EXISTS(SELECT FROM platform.{table} WHERE tenant_id=:tenant
          AND state='processing' AND lease_until<=clock_timestamp())""")
    with worker_transaction(engine, tenant) as connection:
        return bool(
            connection.execute(
                text("SELECT " + " OR ".join(predicates)), {"tenant": tenant}
            ).scalar_one()
        )
