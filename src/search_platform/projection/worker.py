"""Bounded PostgreSQL projection loop; no engine client or authoritative memory queue."""

import logging
import signal
import sys
import time
from pathlib import Path
from threading import Event
from uuid import uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.infrastructure.tracing import active, configure, workflow
from search_platform.projection.store import (
    Claim,
    LeaseLost,
    ProjectionFailure,
    claim_work,
    complete_work,
    read_snapshot,
    retry_work,
    supersede_work,
    tenants_after,
)

HEARTBEAT = Path("/tmp/search-worker-heartbeat")
logger = logging.getLogger(__name__)


@workflow("projection.process")
def process_claim(engine: Engine, claim: Claim, settings: Settings) -> bool:
    try:
        snapshot = read_snapshot(engine, claim)
        revision = complete_work(engine, claim, snapshot)
        logger.info(
            "projection_completed tenant=%s work=%s revision=%s",
            claim.tenant_id,
            claim.work_id,
            revision,
        )
        return True
    except LeaseLost:
        logger.info("projection_lease_lost work=%s", claim.work_id)
        return False
    except ProjectionFailure as exc:
        if exc.code == "INCARNATION_SUPERSEDED":
            return supersede_work(engine, claim)
        logger.warning("projection_retry work=%s code=%s", claim.work_id, exc.code)
        retry_work(
            engine,
            claim,
            exc.code,
            base_seconds=settings.worker_retry_base_seconds,
            max_seconds=settings.worker_retry_max_seconds,
        )
        return False
    except Exception:
        code = "PROJECTION_PROCESSING_FAILED"
        logger.warning("projection_retry work=%s code=%s", claim.work_id, code)
        # If DB is down, this also fails; the committed lease still permits recovery.
        retry_work(
            engine,
            claim,
            code,
            base_seconds=settings.worker_retry_base_seconds,
            max_seconds=settings.worker_retry_max_seconds,
        )
        return False


def main() -> None:
    if "--healthcheck" in sys.argv:
        if not HEARTBEAT.exists() or time.time() - HEARTBEAT.stat().st_mtime > 15:
            raise SystemExit(1)
        return
    logging.basicConfig(level=logging.INFO)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    settings = Settings()
    if settings.kafka_enabled:
        raise SystemExit("Kafka mode uses events.worker for projection and fanout")
    trace_runtime = configure(settings, "projection")
    active.set(trace_runtime)
    engine = build_engine(settings)
    worker_id = str(uuid4())
    cursor = ""
    worked = False
    idle_cycles = 0
    logger.info("Projection worker started worker_id=%s", worker_id)
    try:
        while not stop.is_set():
            try:
                check_database(engine)
                tenants = tenants_after(engine, cursor)
                HEARTBEAT.touch()
                if not tenants:
                    cursor = ""
                    if not worked:
                        idle_cycles = min(idle_cycles + 1, 8)
                        stop.wait(
                            min(
                                max(
                                    settings.worker_poll_seconds, settings.worker_idle_poll_seconds
                                ),
                                settings.worker_poll_seconds * 2 ** (idle_cycles - 1),
                            )
                        )
                    else:
                        idle_cycles = 0
                    worked = False
                    continue
                for tenant in tenants:
                    if stop.is_set():
                        break
                    cursor = tenant
                    from search_platform.catalog.worker import (
                        claim as claim_fanout,
                    )
                    from search_platform.catalog.worker import (
                        process as process_fanout,
                    )

                    for _ in range(settings.worker_fanout_batch_size):
                        if stop.is_set():
                            break
                        fanout = claim_fanout(engine, tenant, settings.worker_lease_seconds)
                        if fanout is None:
                            break
                        worked = True
                        process_fanout(engine, fanout)
                        HEARTBEAT.touch()
                    # Fanout can keep producing ordinary outbox work. A bounded
                    # configurable drain prevents a one-producer/one-consumer turn
                    # from preserving an old FIFO backlog indefinitely. Each claim
                    # keeps its normal transaction, lease and tenant fences.
                    for _ in range(settings.worker_projection_batch_size):
                        if stop.is_set():
                            break
                        claim = claim_work(engine, tenant, worker_id, settings.worker_lease_seconds)
                        if claim is None:
                            break
                        worked = True
                        process_claim(engine, claim, settings)
                        HEARTBEAT.touch()
                    HEARTBEAT.touch()
            except SQLAlchemyError:
                HEARTBEAT.unlink(missing_ok=True)
                logger.warning("Projection database unavailable; durable leases retained")
                stop.wait(settings.worker_poll_seconds)
            except Exception:
                HEARTBEAT.unlink(missing_ok=True)
                logger.exception("Projection loop failed")
                stop.wait(settings.worker_poll_seconds)
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        engine.dispose()
        if trace_runtime is not None:
            trace_runtime.close()


if __name__ == "__main__":
    main()
