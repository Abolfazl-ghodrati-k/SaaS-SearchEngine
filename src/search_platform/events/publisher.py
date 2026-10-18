"""At-least-once bounded relay over transactionally captured SQL intents."""

import logging
import signal
import sys
import time
from pathlib import Path
from threading import Event

from search_platform.configuration.settings import Settings
from search_platform.events.broker import producer, publish
from search_platform.events.lifecycle import resume_deferred
from search_platform.events.schema import CatalogEvent
from search_platform.events.store import (
    claim_delivery,
    delivery_result,
    recover_expired_delivery,
    recover_stalled_delivery,
)
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.projection.store import tenants_after

HEARTBEAT = Path("/tmp/search-kafka-publisher-heartbeat")


def main() -> None:
    if "--healthcheck" in sys.argv:
        raise SystemExit(
            0 if HEARTBEAT.exists() and time.time() - HEARTBEAT.stat().st_mtime < 45 else 1
        )
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
    if not settings.kafka_enabled:
        raise SystemExit("KAFKA_ENABLED required")
    engine, client, stop = build_engine(settings), producer(settings), Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    cursor = ""
    recovery_checked = 0.0
    low_watermarks: dict[int, int] = {}
    tenant_recovery: dict[str, float] = {}
    try:
        while not stop.is_set():
            try:
                check_database(engine)
                if time.monotonic() - recovery_checked >= 60:
                    from search_platform.events.operations import kafka_lag

                    report = kafka_lag(settings)
                    low_watermarks = (
                        {p["partition_id"]: p["low_offset"] for p in report.get("partitions", [])}
                        if report["status"] != "unknown"
                        else {}
                    )
                    recovery_checked = time.monotonic()
                tenants = tenants_after(engine, cursor)
                if not tenants:
                    cursor = ""
                    stop.wait(settings.worker_poll_seconds)
                for tenant in tenants:
                    cursor = tenant
                    if low_watermarks and time.monotonic() - tenant_recovery.get(tenant, 0) >= 60:
                        recovered = recover_expired_delivery(engine, tenant, low_watermarks)
                        recovered += recover_stalled_delivery(engine, tenant)
                        if recovered:
                            logging.warning(
                                "kafka_retention_replay_scheduled tenant=%s count=%s",
                                tenant,
                                recovered,
                            )
                        tenant_recovery.pop(tenant, None)
                        tenant_recovery[tenant] = time.monotonic()
                        if len(tenant_recovery) > 1024:
                            tenant_recovery.pop(next(iter(tenant_recovery)))
                    resumed = resume_deferred(engine, tenant, settings.kafka_batch_size)
                    if resumed:
                        logging.info(
                            "kafka_generation_work_resumed tenant=%s count=%s", tenant, resumed
                        )
                    for _ in range(settings.kafka_batch_size):
                        if stop.is_set():
                            break
                        row = claim_delivery(engine, tenant)
                        if row is None:
                            break
                        try:
                            event = CatalogEvent.from_row(row)
                            partition, offset = publish(
                                client,
                                settings.kafka_catalog_topic,
                                event.partition_key(),
                                event.model_dump_json().encode(),
                            )
                        except Exception:
                            delivery_result(engine, row, None, None)
                            logging.warning(
                                "kafka_delivery_deferred tenant=%s event=%s",
                                tenant,
                                row["event_id"],
                            )
                            break
                        delivery_result(engine, row, partition, offset)
                        HEARTBEAT.touch()
                HEARTBEAT.touch()
            except Exception:
                HEARTBEAT.unlink(missing_ok=True)
                logging.warning("kafka_publisher_unavailable durable_intents_retained")
                stop.wait(settings.worker_poll_seconds)
    finally:
        HEARTBEAT.unlink(missing_ok=True)
        client.flush(12)
        engine.dispose()


if __name__ == "__main__":
    main()
