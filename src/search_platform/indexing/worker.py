"""Private durable indexer; no public search or engine access from acceptance."""

import logging
import signal
import sys
import time
from pathlib import Path
from threading import Event
from uuid import uuid4

from sqlalchemy import text

from search_platform.configuration.compiled_index_construction import claim as claim_construction
from search_platform.configuration.compiled_index_construction import (
    process as process_construction,
)
from search_platform.configuration.settings import Settings
from search_platform.indexing.catchup import claim as claim_catchup
from search_platform.indexing.catchup import process as process_catchup
from search_platform.indexing.catchup import retry as retry_catchup
from search_platform.indexing.cleanup import claim as claim_cleanup
from search_platform.indexing.cleanup import process as process_cleanup
from search_platform.indexing.generations import prepare, seed
from search_platform.indexing.plan_activation import claim as claim_plan_activation
from search_platform.indexing.plan_activation import process as process_plan_activation
from search_platform.indexing.plan_activation import retry as retry_plan_activation
from search_platform.indexing.rebuild import claim as claim_rebuild
from search_platform.indexing.rebuild import process as process_rebuild
from search_platform.indexing.rebuild import retry as retry_rebuild
from search_platform.indexing.rollback import claim as claim_rollback
from search_platform.indexing.rollback import process as process_rollback
from search_platform.indexing.rollback import retry as retry_rollback
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.validation import claim as claim_validation
from search_platform.indexing.validation import process as process_validation
from search_platform.indexing.validation import retry as retry_validation
from search_platform.indexing.visibility import claim as claim_visibility
from search_platform.indexing.visibility import process as process_visibility
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.infrastructure.tracing import active, configure
from search_platform.projection.store import tenants_after, worker_transaction

HEARTBEAT = Path("/tmp/search-indexer-heartbeat")


def main() -> None:
    if "--healthcheck" in sys.argv:
        if not HEARTBEAT.exists() or time.time() - HEARTBEAT.stat().st_mtime > 60:
            raise SystemExit(1)
        return
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
    trace_runtime = configure(settings, "indexing")
    active.set(trace_runtime)
    engine = build_engine(settings)
    adapter = OpenSearch(settings)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    worker = str(uuid4())
    cursor = ""
    worked = False
    try:
        while not stop.is_set():
            try:
                check_database(engine)
                tenants = tenants_after(engine, cursor)
                if not tenants:
                    cursor = ""
                    HEARTBEAT.touch()
                    if not worked:
                        stop.wait(settings.worker_poll_seconds)
                    worked = False
                    continue
                for tenant in tenants:
                    if stop.is_set():
                        break
                    cursor = tenant
                    from search_platform.indexing.scheduling import runnable

                    if not runnable(engine, tenant):
                        HEARTBEAT.touch()
                        continue
                    with worker_transaction(engine, tenant) as connection:
                        generations = list(
                            connection.execute(
                                text(
                                    """SELECT g.generation_id FROM platform.search_generation g
                                    WHERE g.tenant_id=:tenant AND g.generation_plan_id IS NULL
                                      AND (g.state='creating' OR
                                      (g.state='building' AND NOT g.seeding_complete AND NOT EXISTS
                                        (SELECT FROM platform.generation_rebuild r
                                         WHERE r.tenant_id=g.tenant_id
                                           AND r.generation_id=g.generation_id)))
                                    ORDER BY g.created_at LIMIT 8"""
                                ),
                                {"tenant": tenant},
                            ).scalars()
                        )
                    for generation in generations:
                        worked = True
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
                    construction = claim_construction(
                        engine, tenant, worker, settings.worker_lease_seconds
                    )
                    if construction is not None:
                        worked = True
                        if not process_construction(engine, adapter, construction):
                            logging.warning(
                                "Compiled index construction deferred tenant=%s generation=%s",
                                tenant,
                                construction["generation_id"],
                            )
                    rebuild = claim_rebuild(engine, tenant, worker, settings.worker_lease_seconds)
                    if rebuild is not None:
                        worked = True
                        try:
                            process_rebuild(engine, rebuild, adapter=adapter)
                        except Exception:
                            retry_rebuild(engine, rebuild, "REBUILD_PROCESSING_FAILED")
                            logging.warning(
                                "Generation rebuild deferred tenant=%s generation=%s",
                                tenant,
                                rebuild["generation_id"],
                            )
                    catchup = claim_catchup(engine, tenant, worker, settings.worker_lease_seconds)
                    if catchup is not None:
                        worked = True
                        try:
                            process_catchup(engine, catchup, adapter=adapter)
                        except Exception:
                            retry_catchup(engine, catchup, "CATCHUP_PROCESSING_FAILED")
                            logging.warning(
                                "Generation catch-up deferred tenant=%s generation=%s",
                                tenant,
                                catchup["generation_id"],
                            )
                    validation = claim_validation(
                        engine, tenant, worker, settings.worker_lease_seconds
                    )
                    if validation is not None:
                        worked = True
                        try:
                            process_validation(engine, adapter, validation)
                        except EngineFailure as exc:
                            retry_validation(engine, validation, exc.code, terminal=exc.terminal)
                            logging.warning(
                                "Generation validation deferred tenant=%s generation=%s",
                                tenant,
                                validation["generation_id"],
                            )
                        except Exception:
                            retry_validation(engine, validation, "VALIDATION_PROCESSING_FAILED")
                            logging.warning(
                                "Generation validation deferred tenant=%s generation=%s",
                                tenant,
                                validation["generation_id"],
                            )
                    activation = claim_plan_activation(
                        engine, tenant, worker, settings.worker_lease_seconds
                    )
                    if activation is not None:
                        worked = True
                        try:
                            process_plan_activation(engine, adapter, activation)
                        except EngineFailure as exc:
                            retry_plan_activation(
                                engine, activation, exc.code, terminal=exc.terminal
                            )
                            logging.warning(
                                "Plan generation activation deferred tenant=%s generation=%s",
                                tenant,
                                activation["generation_id"],
                            )
                        except Exception:
                            retry_plan_activation(
                                engine, activation, "ACTIVATION_PROCESSING_FAILED"
                            )
                            logging.warning(
                                "Plan generation activation deferred tenant=%s generation=%s",
                                tenant,
                                activation["generation_id"],
                            )
                    rollback = claim_rollback(engine, tenant, worker, settings.worker_lease_seconds)
                    if rollback is not None:
                        worked = True
                        try:
                            process_rollback(engine, adapter, rollback)
                        except EngineFailure as exc:
                            retry_rollback(engine, rollback, exc.code, terminal=exc.terminal)
                            logging.warning(
                                "Generation rollback deferred tenant=%s rollback=%s",
                                tenant,
                                rollback["rollback_id"],
                            )
                        except Exception:
                            retry_rollback(engine, rollback, "ROLLBACK_PROCESSING_FAILED")
                            logging.warning(
                                "Generation rollback deferred tenant=%s rollback=%s",
                                tenant,
                                rollback["rollback_id"],
                            )
                    cleanup = claim_cleanup(engine, tenant, worker, settings.worker_lease_seconds)
                    if cleanup is not None:
                        worked = True
                    if cleanup is not None and not process_cleanup(engine, adapter, cleanup):
                        logging.warning(
                            "Generation cleanup deferred tenant=%s cleanup=%s",
                            tenant,
                            cleanup["cleanup_id"],
                        )
                    # Drain a bounded tenant turn using the existing handlers.
                    # Each new claim retains its own durable lease and fences.
                    for _ in range(settings.worker_index_batch_size):
                        if stop.is_set():
                            break
                        work = (
                            None
                            if settings.kafka_enabled
                            else claim_index(engine, tenant, worker, settings.worker_lease_seconds)
                        )
                        if work is not None:
                            worked = True
                            process_index(engine, adapter, work)
                        visibility = claim_visibility(
                            engine, tenant, worker, settings.worker_lease_seconds
                        )
                        if visibility is not None:
                            worked = True
                            process_visibility(engine, adapter, visibility)
                        HEARTBEAT.touch()
                        if work is None and visibility is None:
                            break
                    HEARTBEAT.touch()
            except Exception:
                logging.warning("Indexer database/loop unavailable; durable work retained")
                HEARTBEAT.unlink(missing_ok=True)
                stop.wait(settings.worker_poll_seconds)
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        adapter.close()
        engine.dispose()
        if trace_runtime is not None:
            trace_runtime.close()


if __name__ == "__main__":
    main()
