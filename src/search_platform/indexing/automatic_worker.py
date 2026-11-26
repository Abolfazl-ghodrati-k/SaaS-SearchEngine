"""Trusted automatic setup scheduler; normal index workers execute engine work."""

import logging
import os
import signal
import sys
import time
from pathlib import Path
from threading import Event

# Health checks must not import compilers and every lifecycle service merely to
# read a heartbeat; doing so can exhaust the probe timeout during cold startup.
if __name__ == "__main__" and "--healthcheck" in sys.argv:
    heartbeat = Path("/tmp/search-automatic-index-heartbeat")
    raise SystemExit(
        0 if heartbeat.exists() and time.time() - heartbeat.stat().st_mtime <= 60 else 1
    )

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from search_platform.configuration import rollout_execution
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing import automatic
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.infrastructure.local_provision import issue_token
from search_platform.projection.store import LeaseLost, tenants_after, worker_transaction
from search_platform.tenancy.authentication import verify_bearer

HEARTBEAT = Path("/tmp/search-automatic-index-heartbeat")
logger = logging.getLogger(__name__)


def tick(scheduler: Engine, engine: Engine, settings: Settings, tenant: str) -> bool:
    if rollout_execution.tick(scheduler, engine, settings, tenant):
        return True
    automatic.discover(scheduler, tenant)
    work = automatic.claim(scheduler, tenant)
    if work is None:
        return False
    try:
        with worker_transaction(scheduler, tenant) as connection:
            source = (
                connection.execute(
                    text("""SELECT principal_id,credential_version
              FROM platform.source_registration WHERE tenant_id=:tenant
              AND source_id=:source AND active"""),
                    {"tenant": tenant, "source": work["source_id"]},
                )
                .mappings()
                .one_or_none()
            )
        if source is None:
            automatic.finish(scheduler, work, error="SOURCE_INACTIVE", retry=True)
            return True
        # Use the same trusted-issuer path as the existing ingestion worker.
        # Only current source authority is used, and every lifecycle call checks
        # it again; no customer bearer token is persisted in setup state.
        token = issue_token(
            settings,
            tenant,
            work["source_id"],
            source["principal_id"],
            source["credential_version"],
        )
        claims = verify_bearer("Bearer " + token, settings)
        automatic.advance(engine, claims, work)
        automatic.finish(scheduler, work)
    except AcceptanceError as exc:
        retry = exc.status >= 500 or exc.status == 401 or exc.error.retryable
        if not retry:
            work["phase"] = "needs_attention"
        automatic.finish(scheduler, work, error=exc.error.code, retry=retry)
    except SQLAlchemyError:
        automatic.finish(scheduler, work, error="DATABASE_UNAVAILABLE", retry=True)
    except Exception as exc:
        logger.error("Automatic setup stage failed kind=%s", type(exc).__name__)
        if work["attempts"] >= 10:
            work["phase"] = "needs_attention"
        automatic.finish(scheduler, work, error="SETUP_INTERNAL_ERROR", retry=True)
    return True


def main() -> None:
    if "--healthcheck" in sys.argv:
        if not HEARTBEAT.exists() or time.time() - HEARTBEAT.stat().st_mtime > 60:
            raise SystemExit(1)
        return
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
    scheduler = build_engine(Settings(database_url=os.environ["WORKER_DATABASE_URL"]))
    engine = build_engine(settings)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    cursor = ""
    try:
        while not stop.is_set():
            try:
                check_database(scheduler)
                tenants = tenants_after(scheduler, cursor)
                if not tenants:
                    cursor = ""
                healthy = True
                for tenant in tenants:
                    if stop.is_set():
                        break
                    cursor = tenant
                    try:
                        tick(scheduler, engine, settings, tenant)
                    except LeaseLost:
                        logger.info("Automatic setup lease changed; replay will resume")
                    except Exception:
                        # No payloads, credentials, SQL parameters or tenant data
                        # in logs. Keep the persisted lease for safe expiration.
                        logger.error("Automatic setup deferred; durable lease retained")
                        healthy = False
                    HEARTBEAT.touch()
                if healthy:
                    HEARTBEAT.touch()
                else:
                    HEARTBEAT.unlink(missing_ok=True)
            except Exception:
                HEARTBEAT.unlink(missing_ok=True)
                logger.error("Automatic setup scheduler unavailable")
            stop.wait(settings.worker_poll_seconds)
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        scheduler.dispose()
        engine.dispose()


if __name__ == "__main__":
    main()
