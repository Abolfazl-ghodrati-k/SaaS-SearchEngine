"""Bounded durable reconciliation worker; it never writes OpenSearch directly."""

import logging
import signal
import sys
import time
from pathlib import Path
from threading import Event
from uuid import uuid4

from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.infrastructure.tracing import active, configure
from search_platform.projection.store import tenants_after, worker_transaction
from search_platform.reconciliation.store import claim, discover_batch, evaluate
from search_platform.search.expiry import expire_sessions, recover_search_billing

HEARTBEAT = Path("/tmp/search-reconciler-heartbeat")
logger = logging.getLogger(__name__)


def main() -> None:
    if "--healthcheck" in sys.argv:
        if not HEARTBEAT.exists() or time.time() - HEARTBEAT.stat().st_mtime > 60:
            raise SystemExit(1)
        return
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
    trace_runtime = configure(settings, "reconciliation")
    active.set(trace_runtime)
    engine = build_engine(settings)
    adapter = OpenSearch(settings)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    worker = str(uuid4())
    cursor = ""
    try:
        while not stop.is_set():
            try:
                check_database(engine)
                tenants = tenants_after(engine, cursor)
                if not tenants:
                    cursor = ""
                    HEARTBEAT.touch()
                    stop.wait(settings.worker_poll_seconds)
                    continue
                for tenant in tenants:
                    cursor = tenant
                    recover_search_billing(engine, tenant)
                    drained = False
                    for _ in range(settings.worker_reconciliation_batch_size):
                        if stop.is_set():
                            break
                        work = claim(engine, tenant, worker, settings.worker_lease_seconds)
                        if work is None:
                            drained = True
                            break
                        evaluate(engine, adapter, work)
                        HEARTBEAT.touch()
                    if drained:
                        # Discovery must not repeatedly reopen healthy rows while
                        # previously discovered, due work is still waiting.
                        with worker_transaction(engine, tenant) as connection:
                            sources = list(
                                connection.execute(
                                    text("""SELECT source_id FROM platform.source_registration
                                    WHERE tenant_id=:tenant AND active=true ORDER BY source_id LIMIT 8"""),
                                    {"tenant": tenant},
                                ).scalars()
                            )
                        for source in sources:
                            discover_batch(
                                engine,
                                tenant,
                                source,
                                100,
                                minimum_interval=settings.worker_reconciliation_scan_seconds,
                            )
                    # One bounded reverse page and expiry batch per tenant turn.
                    # Both return database connections before engine operations.
                    from search_platform.reconciliation.reverse import scan_next

                    scan_next(engine, adapter, tenant)
                    expire_sessions(engine, adapter, tenant)
                    HEARTBEAT.touch()
            except Exception:
                HEARTBEAT.unlink(missing_ok=True)
                logger.exception("Reconciliation loop deferred")
                stop.wait(settings.worker_poll_seconds)
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        adapter.close()
        engine.dispose()
        if trace_runtime is not None:
            trace_runtime.close()


if __name__ == "__main__":
    main()
