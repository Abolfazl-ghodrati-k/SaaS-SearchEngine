"""Worker host only. No claims, acknowledgements or projection until P1.1."""

import logging
import signal
import sys
import time
from pathlib import Path
from threading import Event

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine, check_database

HEARTBEAT = Path("/tmp/search-worker-heartbeat")


def main() -> None:
    if "--healthcheck" in sys.argv:
        if not HEARTBEAT.exists() or time.time() - HEARTBEAT.stat().st_mtime > 15:
            raise SystemExit(1)
        return
    logging.basicConfig(level=logging.INFO)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    engine = build_engine(Settings())
    logging.info("Worker host started; projection handlers are not enabled")
    try:
        while not stop.is_set():
            try:
                check_database(engine)
                HEARTBEAT.touch()
            except Exception:
                HEARTBEAT.unlink(missing_ok=True)
                logging.warning("Worker database readiness failed")
            stop.wait(3)
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        engine.dispose()


if __name__ == "__main__":
    main()
