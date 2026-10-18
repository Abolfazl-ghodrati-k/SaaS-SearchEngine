"""Kafka-gated execution of the existing fenced projection/indexing machinery."""

import json
import logging
import signal
import sys
import time
from pathlib import Path
from threading import Event
from typing import Any
from uuid import UUID, uuid4

from confluent_kafka import TopicPartition  # type: ignore[import-untyped]
from pydantic import ValidationError
from sqlalchemy import Engine

from search_platform.catalog.worker import claim as claim_fanout
from search_platform.catalog.worker import process as process_fanout
from search_platform.configuration.settings import Settings
from search_platform.events.broker import consumer, producer, publish
from search_platform.events.lifecycle import defer_inactive
from search_platform.events.schema import CatalogEvent
from search_platform.events.store import (
    EventAuthorityMismatch,
    attempted,
    authoritative_event,
    handled,
    intent_state,
)
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import claim_work
from search_platform.projection.worker import process_claim

HEARTBEAT = Path("/tmp/search-kafka-consumer-heartbeat")


def process_event(
    engine: Engine, adapter: OpenSearch, settings: Settings, event: CatalogEvent, worker: str
) -> bool:
    authority = authoritative_event(engine, event)
    if authority["handled_at"] is not None or authority["failed_at"] is not None:
        return True
    state = intent_state(engine, event)
    if state in ("completed", "superseded", "cancelled"):
        handled(engine, event)
        return True
    if state is None:
        raise ValueError("EVENT_INTENT_MISSING")
    if event.event_type == "projection":
        claim = claim_work(
            engine,
            event.tenant_id,
            worker,
            settings.worker_lease_seconds,
            work_id=UUID(event.intent["work_id"]),
        )
        if claim is not None:
            attempted(engine, event)
            process_claim(engine, claim, settings)
    elif event.event_type == "fanout":
        fanout = claim_fanout(
            engine,
            event.tenant_id,
            settings.worker_lease_seconds,
            work_id=UUID(event.intent["work_id"]),
        )
        if fanout is not None:
            attempted(engine, event)
            process_fanout(engine, fanout)
    else:
        work = claim_index(
            engine,
            event.tenant_id,
            worker,
            settings.worker_lease_seconds,
            generation_id=UUID(event.intent["generation_id"]),
            item_id=event.entity_id,
            projection_revision=event.intent["projection_revision"],
        )
        if work is not None:
            attempted(engine, event)
            process_index(engine, adapter, work)
        elif defer_inactive(engine, event):
            return True
    if intent_state(engine, event) in ("completed", "superseded", "cancelled"):
        handled(engine, event)
        return True
    return False


def handle_message(
    client: Any,
    deadletters: Any,
    engine: Engine,
    adapter: OpenSearch,
    settings: Settings,
    message: Any,
    worker: str,
) -> bool:
    """Never advance past unfinished work. A failed commit is safe redelivery."""

    def quarantine(reason: str) -> bool:
        # Broker coordinates and a fixed code only. Never echo untrusted tenant
        # identity, raw payload or credentials into the DLQ or application logs.
        evidence = json.dumps(
            {
                "schema_version": 1,
                "reason": reason,
                "topic": settings.kafka_catalog_topic,
                "partition": message.partition(),
                "offset": message.offset(),
            }
        ).encode()
        publish(deadletters, settings.kafka_dlq_topic, b"invalid-envelope", evidence)
        client.commit(message=message, asynchronous=False)
        logging.error("kafka_invalid_envelope_quarantined reason=%s", reason)
        return True

    raw = message.value()
    if not isinstance(raw, bytes) or len(raw) > 8192:
        return quarantine("EVENT_SIZE_INVALID")
    try:
        event = CatalogEvent.model_validate_json(raw)
    except (ValidationError, KeyError):
        return quarantine("EVENT_SCHEMA_INVALID")
    if message.key() != event.partition_key():
        return quarantine("EVENT_PARTITION_KEY_MISMATCH")
    try:
        complete = process_event(engine, adapter, settings, event, worker)
    except EventAuthorityMismatch:
        # Only immutable-envelope mismatch is poison. Database/engine failures
        # still propagate without acknowledging any offset or source work.
        return quarantine("EVENT_AUTHORITY_MISMATCH")
    if complete:
        # Synchronous group coordinator acknowledgement after SQL/engine work.
        client.commit(message=message, asynchronous=False)
        return True
    authority = authoritative_event(engine, event)
    if (
        authority["processing_attempts"] >= settings.kafka_retry_limit
        or intent_state(engine, event) == "quarantined"
    ):
        evidence = json.dumps(
            {
                "schema_version": 1,
                "tenant_id": event.tenant_id,
                "event_id": str(event.event_id),
                "reason": "PROCESSING_RETRY_EXHAUSTED",
                "topic": message.topic(),
                "partition": message.partition(),
                "offset": message.offset(),
            }
        ).encode()
        publish(deadletters, settings.kafka_dlq_topic, event.partition_key(), evidence)
        handled(engine, event, "PROCESSING_RETRY_EXHAUSTED")
        client.commit(message=message, asynchronous=False)
        return True
    client.seek(TopicPartition(message.topic(), message.partition(), message.offset()))
    return False


def main() -> None:
    if "--healthcheck" in sys.argv:
        raise SystemExit(
            0 if HEARTBEAT.exists() and time.time() - HEARTBEAT.stat().st_mtime < 60 else 1
        )
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
    if not settings.kafka_enabled:
        raise SystemExit("KAFKA_ENABLED required")
    engine, adapter = build_engine(settings), OpenSearch(settings)
    client, deadletters, stop = consumer(settings), producer(settings), Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    worker = str(uuid4())
    try:
        check_database(engine)
        client.subscribe([settings.kafka_catalog_topic])
        while not stop.is_set():
            message = client.poll(1)
            if message is None:
                HEARTBEAT.touch()
                continue
            if message.error():
                HEARTBEAT.unlink(missing_ok=True)
                stop.wait(settings.worker_poll_seconds)
                continue
            try:
                if not handle_message(
                    client, deadletters, engine, adapter, settings, message, worker
                ):
                    stop.wait(settings.worker_poll_seconds)
                HEARTBEAT.touch()
            except Exception:
                # Do not poll/commit a later record in this partition after an
                # exception. Close without auto-commit and restart from broker's
                # last durable group offset, including any successful duplicates.
                HEARTBEAT.unlink(missing_ok=True)
                logging.exception("kafka_consumer_unfinished_record retained_offset")
                raise
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        client.close()
        deadletters.flush(12)
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
