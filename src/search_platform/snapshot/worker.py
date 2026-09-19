"""Leased bounded snapshot application loop."""

import logging
import signal
import sys
import time
from pathlib import Path
from threading import Event
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.projection.store import tenants_after
from search_platform.snapshot.apply import (
    ApplyLeaseLost,
    claim_apply,
    process_batch,
    retry_apply,
)

HEARTBEAT = Path("/tmp/snapshot-apply-worker-heartbeat")
logger = logging.getLogger(__name__)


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
    engine = build_engine(settings)
    worker_id, cursor, worked = str(uuid4()), "", False
    try:
        while not stop.is_set():
            try:
                check_database(engine)
                tenants = tenants_after(engine, cursor)
                HEARTBEAT.touch()
                if not tenants:
                    cursor = ""
                    if not worked:
                        stop.wait(settings.worker_poll_seconds)
                    worked = False
                    continue
                for tenant in tenants:
                    cursor = tenant
                    claim = claim_apply(engine, tenant, worker_id, settings.worker_lease_seconds)
                    if claim is None:
                        continue
                    worked = True
                    try:
                        process_batch(engine, claim)
                    except ApplyLeaseLost:
                        logger.info("snapshot_apply_lease_lost snapshot=%s", claim.snapshot_id)
                    except Exception:
                        logger.exception(
                            "snapshot_apply_batch_failed snapshot=%s", claim.snapshot_id
                        )
                        retry_apply(
                            engine,
                            claim,
                            "SNAPSHOT_APPLY_FAILED",
                            settings.worker_retry_base_seconds,
                            settings.worker_retry_max_seconds,
                        )
                    HEARTBEAT.touch()
            except SQLAlchemyError:
                HEARTBEAT.unlink(missing_ok=True)
                stop.wait(settings.worker_poll_seconds)
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        engine.dispose()


if __name__ == "__main__":
    main()
