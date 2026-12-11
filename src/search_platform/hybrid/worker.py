"""Opt-in, tenant/generation-scoped asynchronous product embedding worker."""

import argparse
import logging
import signal
from collections.abc import Callable
from threading import Event
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from search_platform.configuration.hybrid import HybridSettings
from search_platform.configuration.settings import Settings
from search_platform.hybrid import store
from search_platform.hybrid.contracts import EmbeddingManifest
from search_platform.hybrid.encoder import EmbeddingFailure, HTTPEncoder
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.projection.store import LeaseLost


def run_once(
    engine: Engine,
    settings: HybridSettings,
    tenant: str,
    generation: UUID,
    worker: str,
    *,
    encoder_factory: Callable[[HybridSettings, EmbeddingManifest], HTTPEncoder] = HTTPEncoder,
) -> bool:
    if not settings.search_hybrid_enabled or not settings.search_hybrid_worker_enabled:
        return False
    scheduled = store.sync_current(
        engine, tenant, generation, settings.search_hybrid_worker_batch_size
    )
    job = store.claim(
        engine,
        tenant,
        generation,
        worker,
        lease=settings.search_hybrid_worker_lease_seconds,
        retries=settings.search_hybrid_worker_retry_limit,
    )
    if job is None:
        return bool(scheduled)
    try:
        vector = store.cached(engine, job)
        if vector is None:
            manifest = EmbeddingManifest.model_validate(job["manifest"])
            with encoder_factory(settings, manifest) as encoder:
                vector = encoder.encode([job["input_text"]])[0]
        if settings.search_hybrid_enabled and settings.search_hybrid_worker_enabled:
            store.finish(engine, job, vector)
    except LeaseLost:
        pass  # Superseded, paused, retired or expired; never publish this attempt.
    except (EmbeddingFailure, ValueError):
        store.retry(engine, job, retries=settings.search_hybrid_worker_retry_limit)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--generation", type=UUID, required=True)
    parser.add_argument(
        "--once", action="store_true", help="reconcile one batch and process at most one job"
    )
    args = parser.parse_args(argv)
    settings = Settings()
    if not settings.search_hybrid_enabled or not settings.search_hybrid_worker_enabled:
        return 0  # Disabled means no database connection or HTTP client.
    engine = build_engine(settings)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    worker = str(uuid4())
    logging.basicConfig(level=logging.INFO)
    try:
        check_database(engine)
        while not stop.is_set():
            try:
                worked = run_once(engine, settings, args.tenant, args.generation, worker)
            except SQLAlchemyError:
                logging.getLogger(__name__).warning("embedding_database_unavailable")
                worked = False
            if args.once:
                break
            if not worked:
                stop.wait(settings.search_hybrid_worker_poll_seconds)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
