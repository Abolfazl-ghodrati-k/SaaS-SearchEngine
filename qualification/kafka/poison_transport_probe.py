"""Actual poisoned broker copy, durable SQL recovery and same-partition progress."""

import json
import sys
import time
from contextlib import ExitStack, contextmanager
from unittest.mock import Mock
from uuid import uuid4

sys.path.insert(0, "/app/tests")

from sqlalchemy import text
from test_acceptance import body, post, setup
from test_kafka_integration import events
from test_projection import projection

from search_platform.events.broker import consumer, producer, publish
from search_platform.events.schema import CatalogEvent
from search_platform.events.store import claim_delivery, delivery_result, recover_stalled_delivery
from search_platform.events.worker import handle_message


def receive(client, event, deadline=30):
    limit = time.monotonic() + deadline
    while time.monotonic() < limit:
        message = client.poll(1)
        if message is None or message.error():
            continue
        try:
            value = json.loads(message.value())
        except (ValueError, TypeError):
            continue
        if value.get("event_id") == str(event.event_id):
            return message
    raise AssertionError("Expected private broker record was not assigned")


def main():
    with ExitStack() as stack:
        f = stack.enter_context(contextmanager(setup.__wrapped__)())
        f = stack.enter_context(contextmanager(projection.__wrapped__)(f))
        tenant = f["tenants"][0]
        assert post(f, body()).status_code == 202
        row = claim_delivery(f["worker"], tenant)
        event = CatalogEvent.from_row(row)
        cfg = f["settings"].model_copy(
            update={"kafka_consumer_group": "poison-recovery-" + uuid4().hex}
        )
        p, c = producer(cfg), consumer(cfg)
        try:
            forged = event.model_copy(update={"canonical_revision": event.canonical_revision + 1})
            partition, offset = publish(
                p, cfg.kafka_catalog_topic, event.partition_key(), forged.model_dump_json().encode()
            )
            delivery_result(f["worker"], row, partition, offset)
            c.subscribe([cfg.kafka_catalog_topic])
            bad = receive(c, event)
            assert worker_result(c, p, f, cfg, bad)
            original = events(f)[0]
            assert original["handled_at"] is original["failed_at"] is None
            assert CatalogEvent.from_row(original) == event
            assert recover_stalled_delivery(f["worker"], tenant) == 0
            # Accelerate only the scheduler's age in this isolated fault fixture.
            with f["admin"].begin() as connection:
                connection.execute(
                    text(
                        "UPDATE platform.kafka_event SET delivered_at=clock_timestamp()-interval '181 seconds' WHERE tenant_id=:t"
                    ),
                    {"t": tenant},
                )
            assert recover_stalled_delivery(f["worker"], tenant) == 1
            retried = claim_delivery(f["worker"], tenant)
            assert CatalogEvent.from_row(retried) == event
            next_partition, next_offset = publish(
                p, cfg.kafka_catalog_topic, event.partition_key(), event.model_dump_json().encode()
            )
            assert next_partition == partition and next_offset > offset
            delivery_result(f["worker"], retried, next_partition, next_offset)
            good = receive(c, event)
            assert good.value() == event.model_dump_json().encode()
            assert worker_result(c, p, f, cfg, good)
            assert events(f)[0]["handled_at"] is not None
            with f["admin"].connect() as connection:
                assert (
                    connection.execute(
                        text(
                            "SELECT projection_revision FROM platform.item_materialization WHERE tenant_id=:t"
                        ),
                        {"t": tenant},
                    ).scalar_one()
                    == 1
                )
            print(
                json.dumps(
                    {
                        "actual_authority_mismatch_quarantined": True,
                        "durable_sql_intent_preserved": True,
                        "stalled_same_identity_republished": True,
                        "same_partition_progress_and_single_projection": True,
                    }
                ),
                flush=True,
            )
        finally:
            c.close()
            p.flush(12)


def worker_result(c, p, f, cfg, message):
    return handle_message(c, p, f["worker"], Mock(), cfg, message, "poison-probe")


if __name__ == "__main__":
    main()
