"""Real group-coordinator replay after a process dies following durable handling."""

import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from unittest.mock import Mock
from uuid import uuid4

sys.path.insert(0, "/app/tests")
sys.path.insert(0, "/qualification/kafka")

from poison_transport_probe import main as poison_probe
from sqlalchemy import text
from test_acceptance import body, post, setup
from test_projection import projection

from search_platform.events.broker import consumer, producer, publish
from search_platform.events.schema import CatalogEvent
from search_platform.events.store import claim_delivery, delivery_result
from search_platform.events.worker import handle_message

CHILD = """
import os,sys,time
from pydantic import SecretStr
from unittest.mock import Mock
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.events.broker import consumer
from search_platform.events.schema import CatalogEvent
from search_platform.events.worker import process_event
cfg=Settings(database_url=SecretStr(os.environ['TEST_WORKER_URL']),kafka_consumer_group=sys.argv[1])
e=build_engine(cfg)
c=consumer(cfg)
c.subscribe([cfg.kafka_catalog_topic])
limit=time.monotonic()+35
while time.monotonic()<limit:
 m=c.poll(1)
 if m is None or m.error(): continue
 try: event=CatalogEvent.model_validate_json(m.value())
 except ValueError: continue
 if str(event.event_id)!=sys.argv[2]: continue
 assert process_event(e,Mock(),cfg,event,'crash-before-offset')
 os._exit(23)
raise AssertionError('target record not assigned')
"""


def main():
    with ExitStack() as stack:
        f = stack.enter_context(contextmanager(setup.__wrapped__)())
        f = stack.enter_context(contextmanager(projection.__wrapped__)(f))
        tenant = f["tenants"][0]
        assert post(f, body()).status_code == 202
        row = claim_delivery(f["worker"], tenant)
        event = CatalogEvent.from_row(row)
        cfg = f["settings"].model_copy(
            update={"kafka_consumer_group": "consumer-crash-" + uuid4().hex}
        )
        p, c = producer(cfg), consumer(cfg)
        try:
            partition, offset = publish(
                p, cfg.kafka_catalog_topic, event.partition_key(), event.model_dump_json().encode()
            )
            delivery_result(f["worker"], row, partition, offset)
            child = subprocess.run(
                [sys.executable, "-c", CHILD, cfg.kafka_consumer_group, str(event.event_id)],
                capture_output=True,
                timeout=45,
                env=os.environ.copy(),
            )
            assert child.returncode == 23, child.stderr.decode()
            with f["admin"].connect() as connection:
                assert connection.execute(
                    text(
                        "SELECT handled_at IS NOT NULL FROM platform.kafka_event "
                        "WHERE tenant_id=:t AND event_id=:e"
                    ),
                    {"t": tenant, "e": event.event_id},
                ).scalar_one()
            print(
                json.dumps(
                    {"durable_handling_before_process_exit": True, "offset_commit_omitted": True}
                ),
                flush=True,
            )
            c.subscribe([cfg.kafka_catalog_topic])
            deadline = time.monotonic() + 100
            replayed = False
            while time.monotonic() < deadline:
                message = c.poll(1)
                if message is None or message.error():
                    continue
                if message.value() == event.model_dump_json().encode():
                    assert handle_message(
                        c, p, f["worker"], Mock(), cfg, message, "replacement-consumer"
                    )
                    replayed = True
                    break
            assert replayed, "Group did not reassign uncommitted record after member crash"
            with f["admin"].connect() as connection:
                assert (
                    connection.execute(
                        text(
                            "SELECT projection_revision FROM platform.item_materialization "
                            "WHERE tenant_id=:t"
                        ),
                        {"t": tenant},
                    ).scalar_one()
                    == 1
                )
            print(
                json.dumps(
                    {
                        "crashed_member_reassigned": True,
                        "durable_duplicate_replayed": True,
                        "single_projection_revision": True,
                        "real_broker_offset_committed": True,
                    }
                ),
                flush=True,
            )
        finally:
            c.close()
            p.flush(12)


if __name__ == "__main__":
    main()
    poison_probe()
