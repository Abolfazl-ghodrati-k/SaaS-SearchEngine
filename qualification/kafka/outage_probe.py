"""Isolated real broker-outage probe; parent controls only its qualification broker.

Run in the test image with /evidence writable and an isolated real broker.
The parent stops Kafka after ready, signals broker-down, then restarts it after
write-durable and signals broker-up. No credentials enter evidence.
"""

import json
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, "/app/tests")

from sqlalchemy import text
from test_acceptance import body, post, setup
from test_indexing import generation, indexing
from test_projection import projection
from test_publication import publication

from search_platform.events.broker import consumer, producer, publish
from search_platform.events.schema import CatalogEvent
from search_platform.events.store import claim_delivery, delivery_result, health
from search_platform.events.worker import handle_message
from search_platform.indexing.document import index_name
from search_platform.indexing.visibility import claim as visibility_claim
from search_platform.indexing.visibility import process as visibility_process
from search_platform.projection.store import worker_transaction

ROOT = Path("/evidence")


def signal(name):
    ROOT.joinpath(name).write_text("ready\n")


def wait_for(name):
    until = time.monotonic() + 180
    while time.monotonic() < until:
        if ROOT.joinpath(name).exists():
            return
        time.sleep(0.25)
    raise TimeoutError(name)


def main():
    result = {
        "scope": "one synthetic tenant, real canonical API/outbox/Kafka/index/visibility, broker outage"
    }
    with ExitStack() as stack:
        f = stack.enter_context(contextmanager(setup.__wrapped__)())
        f = stack.enter_context(contextmanager(projection.__wrapped__)(f))
        f = stack.enter_context(contextmanager(indexing.__wrapped__)(f))
        tenant = f["tenants"][0]
        target = generation(f)
        cfg = f["settings"].model_copy(
            update={"kafka_consumer_group": "outage-qualification-" + uuid4().hex}
        )
        signal("ready")
        wait_for("broker-down")
        accepted = post(f, body(payload={"title": "Outage durable catalog"}))
        assert accepted.status_code == 202, accepted.text
        assert publication(f, 0, ["same-item"]).status_code == 202
        p = producer(cfg)
        c = consumer(cfg)
        try:
            row = claim_delivery(f["worker"], tenant)
            assert row is not None
            event = CatalogEvent.from_row(row)
            try:
                publish(
                    p,
                    cfg.kafka_catalog_topic,
                    event.partition_key(),
                    event.model_dump_json().encode(),
                )
            except RuntimeError:
                delivery_result(f["worker"], row, None, None)
            else:
                raise AssertionError("stopped broker acknowledged delivery")
            with worker_transaction(f["worker"], tenant) as conn:
                assert (
                    conn.execute(
                        text("SELECT count(*) FROM platform.kafka_event WHERE delivered_at IS NULL")
                    ).scalar_one()
                    == 2
                )
            result["canonical_write_durable_while_broker_down"] = True
            signal("write-durable")
            wait_for("broker-up")
            c.subscribe([cfg.kafka_catalog_topic])
            deadline = time.monotonic() + 90
            handled = 0
            while time.monotonic() < deadline:
                row = claim_delivery(f["worker"], tenant)
                if row is not None:
                    event = CatalogEvent.from_row(row)
                    partition, offset = publish(
                        p,
                        cfg.kafka_catalog_topic,
                        event.partition_key(),
                        event.model_dump_json().encode(),
                    )
                    delivery_result(f["worker"], row, partition, offset)
                message = c.poll(0.2)
                if message is not None and not message.error():
                    decoded = CatalogEvent.model_validate_json(message.value())
                    if decoded.tenant_id != tenant:
                        # This unique qualification group does not own retained
                        # events from already-cleaned independent test tenants.
                        c.commit(message=message, asynchronous=False)
                    else:
                        assert handle_message(
                            c, p, f["worker"], f["adapter"], cfg, message, "outage-probe"
                        )
                        handled += 1
                with worker_transaction(f["worker"], tenant) as conn:
                    pending = conn.execute(
                        text("SELECT count(*) FROM platform.kafka_event WHERE handled_at IS NULL")
                    ).scalar_one()
                if not pending:
                    break
            else:
                raise TimeoutError("recovery convergence")
            f["adapter"].refresh(index_name(target))
            while work := visibility_claim(f["worker"], tenant, "outage-visibility"):
                assert visibility_process(f["worker"], f["adapter"], work)
            hits = f["adapter"].lexical_search(target, tenant, "Outage durable catalog")
            assert [hit["item_id"] for hit in hits] == ["same-item"]
            result.update(
                handled_messages=handled,
                recovered_index_items=len(hits),
                health=health(f["worker"], tenant),
                passed=True,
            )
        finally:
            c.close()
            p.flush(12)
    ROOT.joinpath("result.json").write_text(json.dumps(result, indent=2, default=str))
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
