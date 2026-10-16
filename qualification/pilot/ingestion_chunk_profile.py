"""Profile one actually leased source bulk chunk in the existing worker container."""

import cProfile
import io
import json
import os
import pstats
import time

from sqlalchemy import create_engine, event, text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token
from search_platform.ingestion import bulk, objects
from search_platform.projection.store import worker_transaction
from search_platform.tenancy.authentication import verify_bearer

settings = Settings()
scheduler = create_engine(os.environ["WORKER_DATABASE_URL"])
engine = build_engine(settings)
tenant = os.environ.get("INGESTION_PROFILE_TENANT", "pilot-20261009-pilot-pars")
with worker_transaction(scheduler, tenant) as c:
    source = (
        c.execute(
            text(
                "SELECT source_id,principal_id,credential_version FROM platform.source_registration WHERE tenant_id=:tenant AND active ORDER BY source_id LIMIT 1"
            ),
            {"tenant": tenant},
        )
        .mappings()
        .one()
    )
claims = verify_bearer(
    "Bearer "
    + issue_token(
        settings, tenant, source["source_id"], source["principal_id"], source["credential_version"]
    ),
    settings,
)
work = None
claim_deadline = time.monotonic() + 30
claim_attempts = 0
while time.monotonic() < claim_deadline:
    claim_attempts += 1
    work = bulk.claim(engine, claims, 300)
    if work is not None:
        break
    time.sleep(0.2)
assert work is not None, "No due source work in bounded window; no profile claim occurred"
queries = []


@event.listens_for(engine, "before_cursor_execute")
def before(c, cursor, statement, parameters, context, many):
    context.profile_began = time.perf_counter()


@event.listens_for(engine, "after_cursor_execute")
def after(c, cursor, statement, parameters, context, many):
    queries.append((time.perf_counter() - context.profile_began) * 1000)


profiler = cProfile.Profile()
wall, cpu = time.perf_counter(), time.process_time()
profiler.enable()
try:
    result = bulk.process(
        engine, claims, objects.ObjectStore(settings.object_storage_directory), work
    )
except Exception as exc:
    result = {"error_kind": type(exc).__name__, "completed": False}
finally:
    profiler.disable()
report = io.StringIO()
pstats.Stats(profiler, stream=report).strip_dirs().sort_stats("cumulative").print_stats(35)
print(
    json.dumps(
        {
            "tenant": tenant,
            "operation": work["operation_id"],
            "result": result,
            "wall_seconds": time.perf_counter() - wall,
            "cpu_seconds": time.process_time() - cpu,
            "diagnostic_lease_seconds": 300,
            "bounded_claim_attempts": claim_attempts,
            "cursor_chunk": work["cursor_chunk"],
            "profiling_overhead": True,
            "sql_calls": len(queries),
            "sql_client_wall_ms": sum(queries),
            "profile": report.getvalue(),
        }
    )
)
engine.dispose()
scheduler.dispose()
