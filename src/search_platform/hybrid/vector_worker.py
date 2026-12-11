"""Publish derived vectors separately from the immutable lexical generation index."""

import argparse
import logging
import signal
from threading import Event
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from search_platform.configuration.hybrid import HybridSettings
from search_platform.configuration.settings import Settings
from search_platform.evaluation.contracts import hash_document
from search_platform.hybrid import vector_store
from search_platform.hybrid.vector_contract import HASH_FIELD, document
from search_platform.hybrid.vector_engine import VectorEngine
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import LeaseLost


def run_once(
    engine: Engine, adapter: OpenSearch, settings: HybridSettings, tenant: str, generation: UUID
) -> bool:
    if not settings.search_hybrid_enabled or not settings.search_hybrid_vector_enabled:
        return False
    allocation = vector_store.allocate(engine, tenant, generation)
    if allocation is None:
        return False
    target, saved_uuid = allocation
    service = VectorEngine(adapter)
    physical_uuid = service.ensure(target, saved_uuid)
    vector_store.pin_uuid(engine, target, physical_uuid)
    rows = vector_store.batch(engine, target, settings.search_hybrid_worker_batch_size)
    published = []
    for row in rows:
        if not settings.search_hybrid_enabled or not settings.search_hybrid_vector_enabled:
            break
        try:
            body = document(target, row)
        except (ValueError, KeyError, TypeError):
            vector_store.record(
                engine,
                target,
                row,
                hash_document({"hash": row["content_hash"], "version": row["document_version"]}),
                error="VECTOR_DOCUMENT_INVALID",
            )
            continue
        if service.write(target, physical_uuid, body, row["document_version"]):
            published.append((row, body[HASH_FIELD]))
    if published:
        service.refresh(target, physical_uuid)
        for row, digest in published:
            vector_store.record(engine, target, row, digest)
    return bool(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--generation", type=UUID, required=True)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    settings = Settings()
    if not settings.search_hybrid_enabled or not settings.search_hybrid_vector_enabled:
        return 0
    engine = build_engine(settings)
    adapter: OpenSearch | None = None
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    logging.basicConfig(level=logging.INFO)
    try:
        adapter = OpenSearch(settings)
        check_database(engine)
        while not stop.is_set():
            try:
                worked = run_once(engine, adapter, settings, args.tenant, args.generation)
            except LeaseLost:
                worked = False
            except EngineFailure as exc:
                logging.getLogger(__name__).warning("vector_engine_failure code=%s", exc.code)
                if exc.terminal:
                    return 2
                worked = False
            except SQLAlchemyError:
                logging.getLogger(__name__).warning("vector_database_unavailable")
                worked = False
            if args.once:
                break
            if not worked:
                stop.wait(settings.search_hybrid_worker_poll_seconds)
    finally:
        try:
            if adapter is not None:
                adapter.close()
        finally:
            engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
