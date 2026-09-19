"""Private durable indexer; no public search or engine access from acceptance."""

import logging
import signal
import sys
import time
from pathlib import Path
from threading import Event
from uuid import uuid4

from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.indexing.generations import prepare, seed
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim as claim_visibility
from search_platform.indexing.visibility import process as process_visibility
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import tenants_after, worker_transaction

HEARTBEAT = Path("/tmp/search-indexer-heartbeat")


def main() -> None:
    if "--healthcheck" in sys.argv:
        if not HEARTBEAT.exists() or time.time() - HEARTBEAT.stat().st_mtime > 60:
            raise SystemExit(1)
        return
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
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
                for tenant in tenants:
                    if stop.is_set():
                        break
                    cursor = tenant
                    with worker_transaction(engine, tenant) as connection:
                        generations = list(
                            connection.execute(
                                text(
                                    "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:tenant AND (state='creating' OR (state='building' AND NOT seeding_complete)) ORDER BY created_at LIMIT 8"
                                ),
                                {"tenant": tenant},
                            ).scalars()
                        )
                    for generation in generations:
                        try:
                            prepare(engine, adapter, tenant, generation)
                            seed(engine, tenant, generation)
                        except Exception:
                            logging.warning(
                                "Generation preparation deferred tenant=%s generation=%s",
                                tenant,
                                generation,
                            )
                        HEARTBEAT.touch()
                    work = claim_index(engine, tenant, worker, settings.worker_lease_seconds)
                    if work is not None:
                        process_index(engine, adapter, work)
                    visibility = claim_visibility(
                        engine, tenant, worker, settings.worker_lease_seconds
                    )
                    if visibility is not None:
                        process_visibility(engine, adapter, visibility)
                    HEARTBEAT.touch()
            except Exception:
                logging.warning("Indexer database/loop unavailable; durable work retained")
                HEARTBEAT.unlink(missing_ok=True)
                stop.wait(settings.worker_poll_seconds)
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
