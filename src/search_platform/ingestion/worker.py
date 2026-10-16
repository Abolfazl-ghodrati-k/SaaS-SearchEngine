"""Dedicated source-scoped application worker for leased canonical imports."""

import logging
import os
import signal
import sys
import time
from pathlib import Path
from threading import Event

from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token
from search_platform.infrastructure.tracing import active, configure
from search_platform.ingestion import bulk, objects
from search_platform.projection.store import tenants_after, worker_transaction
from search_platform.tenancy.authentication import verify_bearer

HEARTBEAT = Path("/tmp/search-ingestion-heartbeat")


def main() -> None:
    if "--healthcheck" in sys.argv:
        if not HEARTBEAT.exists() or time.time() - HEARTBEAT.stat().st_mtime > 30:
            raise SystemExit(1)
        return
    settings = Settings()
    trace_runtime = configure(settings, "ingestion")
    active.set(trace_runtime)
    scheduler = build_engine(Settings(database_url=os.environ["WORKER_DATABASE_URL"]))
    engine = build_engine(settings)
    store = objects.ObjectStore(settings.object_storage_directory)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    cursor = ""
    idle_cycles = 0
    try:
        while not stop.is_set():
            worked = False
            try:
                tenants = tenants_after(scheduler, cursor)
                if not tenants:
                    cursor = ""
                HEARTBEAT.touch()
                for tenant in tenants:
                    cursor = tenant
                    with worker_transaction(scheduler, tenant) as connection:
                        sources = (
                            connection.execute(
                                text(
                                    "SELECT source_id,principal_id,credential_version FROM platform.source_registration WHERE tenant_id=:tenant AND active ORDER BY source_id"
                                ),
                                {"tenant": tenant},
                            )
                            .mappings()
                            .all()
                        )
                    for source in sources:
                        token = issue_token(
                            settings,
                            tenant,
                            source["source_id"],
                            source["principal_id"],
                            source["credential_version"],
                        )
                        claims = verify_bearer("Bearer " + token, settings)
                        work = bulk.claim(engine, claims, settings.worker_lease_seconds)
                        if work is not None:
                            worked = True
                            bulk.process(engine, claims, store, work)
                        HEARTBEAT.touch()
            except Exception:
                HEARTBEAT.unlink(missing_ok=True)
                logging.exception("Canonical import worker deferred; durable lease retained")
            if not worked:
                idle_cycles = min(idle_cycles + 1, 8)
                stop.wait(
                    min(
                        max(settings.worker_poll_seconds, settings.worker_idle_poll_seconds),
                        settings.worker_poll_seconds * 2 ** (idle_cycles - 1),
                    )
                )
            else:
                idle_cycles = 0
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        scheduler.dispose()
        engine.dispose()
        if trace_runtime is not None:
            trace_runtime.close()


if __name__ == "__main__":
    main()
