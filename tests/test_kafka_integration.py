"""Real SQL atomic capture and fenced Kafka handler integration."""

import os
from unittest.mock import Mock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_profile_search import populated, search
from test_projection import projection as projection
from test_rich_catalog import send

from search_platform.canonical_acceptance.service import accept_item
from search_platform.contracts.acceptance import ItemCreate
from search_platform.events.schema import CatalogEvent
from search_platform.events.store import authoritative_event, claim_delivery, delivery_result
from search_platform.events.worker import process_event
from search_platform.projection.store import worker_transaction
from search_platform.tenancy.authentication import verify_bearer

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real Compose dependencies required"
)


def events(f):
    with f["admin"].connect() as connection:
        return [
            dict(row)
            for row in connection.execute(
                text(
                    "SELECT * FROM platform.kafka_event WHERE tenant_id=:tenant ORDER BY created_at,event_id"
                ),
                {"tenant": f["tenants"][0]},
            ).mappings()
        ]


def claims(f, index=0):
    return verify_bearer("Bearer " + f["tokens"][index], f["settings"])


def test_commit_duplicate_and_rollback_capture_atomically(setup):
    f = setup
    assert post(f, body()).status_code == 202
    assert post(f, body()).status_code == 200
    captured = events(f)
    assert len(captured) == 1
    assert captured[0]["origin"] == "projection"
    assert captured[0]["canonical_revision"] == 1
    assert captured[0]["delivered_at"] is None
    value = ItemCreate.model_validate(
        body(event_id="rolled-back", entity={"type": "item", "id": "rollback-item"})
    )

    def fail(stage):
        if stage == "before_commit":
            raise RuntimeError("rollback injection")

    with pytest.raises(RuntimeError):
        accept_item(f["runtime"], claims(f), value, "rollback", checkpoint=fail)
    assert events(f) == captured


def test_catalog_reference_captures_root_mutation(setup):
    f = setup
    response = send(f)
    assert response.status_code == 202, response.text
    row = events(f)[0]
    assert row["origin"] == "fanout" and row["entity_type"] == "brand"
    assert row["canonical_revision"] == 1 and row["source_id"] == "source"


def test_delivery_lease_requires_matching_ack_and_survives_retry(projection):
    f = projection
    assert post(f, body()).status_code == 202
    first = claim_delivery(f["worker"], f["tenants"][0])
    assert first is not None
    assert claim_delivery(f["worker"], f["tenants"][0]) is None
    delivery_result(f["worker"], first, None, None)
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.kafka_event SET next_attempt_at=clock_timestamp() WHERE tenant_id=:tenant"
            ),
            {"tenant": f["tenants"][0]},
        )
    second = claim_delivery(f["worker"], f["tenants"][0])
    assert second["event_id"] == first["event_id"]
    delivery_result(f["worker"], first, 0, 10)
    assert events(f)[0]["delivered_at"] is None
    delivery_result(f["worker"], second, 1, 11)
    assert events(f)[0]["offset_id"] == 11


def test_consumer_uses_exact_intent_and_rejects_corrupt_tenant(projection):
    f = projection
    assert post(f, body()).status_code == 202
    event = CatalogEvent.from_row(events(f)[0])
    assert process_event(f["worker"], Mock(), f["settings"], event, "kafka-test")
    assert events(f)[0]["handled_at"] is not None
    assert process_event(f["worker"], Mock(), f["settings"], event, "duplicate")
    with pytest.raises(ValueError, match="AUTHORITY"):
        authoritative_event(f["worker"], event.model_copy(update={"tenant_id": f["tenants"][1]}))
    with worker_transaction(f["worker"], f["tenants"][1]) as c:
        assert c.execute(text("SELECT count(*) FROM platform.kafka_event")).scalar_one() == 0
    with worker_transaction(f["worker"], f["tenants"][0]) as c:
        with pytest.raises(DBAPIError):
            c.execute(text("UPDATE platform.kafka_event SET canonical_revision=2"))


def test_indexed_pit_pagination_survives_canonical_change_without_proof_reads(
    indexing, monkeypatch
):
    from sqlalchemy import event as sql_event

    f = indexing
    populated(f)
    f["client"].app.state.settings.search_indexed_enabled = True
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    sql_event.listen(f["client"].app.state.engine, "before_cursor_execute", capture)
    original = f["client"].app.state.search_engine.request

    def engine_request(*a, **k):
        assert f["client"].app.state.engine.pool.checkedout() == 0
        return original(*a, **k)

    monkeypatch.setattr(f["client"].app.state.search_engine, "request", engine_request)
    try:
        first = search(f, {"q": "shared", "size": 1, "facets": ["identifier"]})
        assert first.status_code == 200, first.text
        value = first.json()
        assert value["total_scope"] == "indexed_pit_matches" and value["item_total"] == 3
        assert not any(
            fragment in statement
            for statement in statements
            for fragment in (
                "search_candidate_proofs",
                "catalog_candidate_payload",
                "exact_search_snapshot_item",
                "canonical_item",
            )
        )
        # A committed canonical change remains absent from this frozen indexed
        # snapshot until asynchronous workers update the projection.
        from test_mutation_lifecycle import mutation

        with f["admin"].connect() as c:
            receipt = c.execute(
                text(
                    "SELECT jsonb_build_object('entity',jsonb_build_object('incarnation',incarnation),'result',jsonb_build_object('head_revision',head_revision,'domain_revision',domain_revision)) FROM platform.canonical_item WHERE tenant_id=:tenant AND item_id='a'"
                ),
                {"tenant": f["tenants"][0]},
            ).scalar_one()
        changed = post(
            f,
            mutation(
                "replace",
                receipt,
                event="after-pit",
                title="changed canonical title",
                entity={"type": "item", "id": "a"},
            ),
        )
        assert changed.status_code == 202, changed.text
        statements.clear()
        seen = [x["item_id"] for x in value["items"]]
        while value["next_cursor"]:
            response = search(
                f,
                {
                    "q": "shared",
                    "size": 1,
                    "facets": ["identifier"],
                    "cursor": value["next_cursor"],
                },
            )
            assert response.status_code == 200, response.text
            value = response.json()
            seen += [x["item_id"] for x in value["items"]]
        assert len(seen) == len(set(seen)) == 3
        assert not any(
            "search_candidate_proofs" in sql
            or "catalog_candidate_payload" in sql
            or "exact_search_snapshot_item" in sql
            or "canonical_item" in sql
            for sql in statements
        )
    finally:
        sql_event.remove(f["client"].app.state.engine, "before_cursor_execute", capture)
        f["client"].app.state.settings.search_indexed_enabled = False


def test_indexed_cursor_foreign_owner_and_immediate_revocation(indexing):
    f = indexing
    populated(f)
    f["client"].app.state.settings.search_indexed_enabled = True
    try:
        response = search(f, {"q": "shared", "size": 1})
        assert response.status_code == 200, response.text
        cursor = response.json()["next_cursor"]
        foreign = search(f, {"q": "shared", "size": 1, "cursor": cursor}, index=1)
        assert foreign.status_code in (400, 409)
        with f["admin"].begin() as c:
            c.execute(
                text(
                    "UPDATE platform.source_registration SET active=false WHERE tenant_id=:tenant AND source_id='source'"
                ),
                {"tenant": f["tenants"][0]},
            )
        revoked = search(f, {"q": "shared", "size": 1, "cursor": cursor})
        assert revoked.status_code == 401
    finally:
        f["client"].app.state.settings.search_indexed_enabled = False


def test_indexed_exact_nested_facets_and_offer_sort(indexing, monkeypatch):
    from test_rich_profile_search import rich

    f = indexing
    rich(f, monkeypatch)
    query = {
        "q": "shared",
        "currency": "USD",
        "amount_scale": 2,
        "filters": [{"field": "stock", "operator": "equals", "value": "in_stock"}],
        "sort": {"field": "price", "direction": "asc"},
        "facets": ["seller", "price", "brand"],
    }
    before = search(f, query)
    assert before.status_code == 200, before.text
    f["client"].app.state.settings.search_indexed_enabled = True
    try:
        result = search(f, query)
        assert result.status_code == 200, result.text
        for field in ("items", "facets", "item_total", "selected_offers"):
            assert result.json()[field] == before.json()[field]
    finally:
        f["client"].app.state.settings.search_indexed_enabled = False


def test_reopened_sql_repairs_reopen_transport_event(projection):
    f = projection
    assert post(f, body()).status_code == 202
    item = CatalogEvent.from_row(events(f)[0])
    assert process_event(f["worker"], Mock(), f["settings"], item, "first")
    assert events(f)[0]["handled_at"] is not None
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.outbox SET state='pending', completed_at=NULL,projected_revision=NULL,projected_head_revision=NULL WHERE tenant_id=:tenant"
            ),
            {"tenant": f["tenants"][0]},
        )
    row = events(f)[0]
    assert row["event_id"] == item.event_id
    assert row["handled_at"] is None and row["delivered_at"] is None
    assert process_event(f["worker"], Mock(), f["settings"], item, "repair")


@pytest.mark.skipif(os.environ.get("KAFKA_TEST_ENABLED") != "1", reason="real broker required")
def test_real_broker_ack_and_projection_delivery(projection):
    import time
    from uuid import uuid4

    from search_platform.events.broker import consumer, producer, publish
    from search_platform.events.worker import handle_message

    f = projection
    assert post(f, body()).status_code == 202
    row = claim_delivery(f["worker"], f["tenants"][0])
    item = CatalogEvent.from_row(row)
    cfg = f["settings"].model_copy(update={"kafka_consumer_group": "qualification-" + uuid4().hex})
    p, c = producer(cfg), consumer(cfg)
    try:
        partition, offset = publish(
            p, cfg.kafka_catalog_topic, item.partition_key(), item.model_dump_json().encode()
        )
        delivery_result(f["worker"], row, partition, offset)
        c.subscribe([cfg.kafka_catalog_topic])
        until = time.monotonic() + 20
        delivered = False
        while time.monotonic() < until:
            message = c.poll(1)
            if message is None or message.error():
                continue
            if message.value() == item.model_dump_json().encode():
                assert handle_message(c, p, f["worker"], Mock(), cfg, message, "real-consumer")
                delivered = True
                break
        assert delivered
        assert events(f)[0]["handled_at"] is not None
    finally:
        c.close()
        p.flush(12)


def test_health_reports_old_backlog_as_degraded(projection):
    from search_platform.events.store import health

    f = projection
    assert post(f, body()).status_code == 202
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.kafka_event SET mutation_at=clock_timestamp()-interval '181 seconds' WHERE tenant_id=:tenant"
            ),
            {"tenant": f["tenants"][0]},
        )
    report = health(f["worker"], f["tenants"][0])
    assert report["status"] == "degraded"
    assert report["delivery_backlog"] == report["processing_backlog"] == 1
    assert report["oldest_unprocessed_seconds"] >= 180
    assert report["freshness_qualified"] is False


def test_completed_pretransport_history_does_not_block_current_delivery(projection):
    from search_platform.events.store import health

    f = projection
    tenant = f["tenants"][0]
    assert post(f, body()).status_code == 202
    event = CatalogEvent.from_row(events(f)[0])
    assert process_event(f["worker"], Mock(), f["settings"], event, "pretransport")
    assert claim_delivery(f["worker"], tenant) is None
    report = health(f["worker"], tenant)
    assert report["delivery_backlog"] == report["processing_backlog"] == 0
    assert report["completed_without_transport"] == 1
    assert events(f)[0]["delivered_at"] is None  # No fabricated broker evidence.
    assert post(f, body(event_id="new", entity={"type": "item", "id": "new"})).status_code == 202
    current = claim_delivery(f["worker"], tenant)
    assert current["entity_id"] == "new"
    assert len(events(f)) == 2  # Historical evidence remains intact.


@pytest.fixture
def historical_transport_database(monkeypatch):
    from uuid import uuid4

    from alembic.config import Config
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url

    name = "historical_transport_" + uuid4().hex
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    historical = create_engine(admin.url.set(database=name))
    app = create_engine(make_url(os.environ["DATABASE_URL"]).set(database=name))
    worker = create_engine(make_url(os.environ["TEST_WORKER_URL"]).set(database=name))
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
        monkeypatch.setenv("DATABASE_URL", historical.url.render_as_string(hide_password=False))
        yield config, {"admin": historical, "runtime": app, "worker": worker}
    finally:
        for engine in (worker, app, historical):
            engine.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_visibility_backfill_requires_matching_incarnation(historical_transport_database):
    from uuid import uuid4

    from alembic import command

    from search_platform.events.store import health
    from search_platform.indexing.document import index_name
    from search_platform.infrastructure.local_provision import provision

    config, f = historical_transport_database
    command.upgrade(config, "0077")
    tenant = "historical-visibility"
    provision(f["admin"], tenant, "source")
    f["tenants"] = [tenant]
    generation = uuid4()
    values = {
        "tenant": tenant,
        "generation": generation,
        "physical": index_name(generation),
        "incarnation": uuid4(),
        "hash": "sha256:" + "a" * 64,
    }
    # Seed the source row, completed index work and real retained visibility
    # proof directly in their 0077 schemas. Inserting the work captures the
    # event via the original trigger.
    with f["admin"].begin() as c:
        c.execute(
            text("""INSERT INTO platform.canonical_item
              (placement_bucket,tenant_id,source_id,item_id,incarnation,head_revision,
               domain_revision,lifecycle,metadata,scope_id,authority_generation,scope_epoch,created_at)
              VALUES (0,:tenant,'source','item',:incarnation,1,1,'active','{}','items',1,1,now())"""),
            values,
        )
        c.execute(
            text("""INSERT INTO platform.item_materialization
              (placement_bucket,tenant_id,item_id,incarnation,source_head_revision,
               source_domain_revision,projection_revision,schema_version,placement_epoch,document,
               content_hash,dependencies,indexing_state,materialized_at)
              VALUES (0,:tenant,'item',:incarnation,1,1,1,'item-title-v1',1,'{}',:hash,'[]','indexed',now())"""),
            values,
        )
        c.execute(
            text("""INSERT INTO platform.search_generation
              (placement_bucket,tenant_id,generation_id,physical_index,state)
              VALUES (0,:tenant,:generation,:physical,'building')"""),
            values,
        )
        c.execute(
            text("""INSERT INTO platform.index_work
              (placement_bucket,tenant_id,generation_id,item_id,projection_revision,generation_epoch,
               incarnation,canonical_revision,materialization,materialization_hash,state,completed_at)
              VALUES (0,:tenant,:generation,'item',1,1,:incarnation,1,'{}',:hash,'completed',now())"""),
            values,
        )
        c.execute(
            text("""INSERT INTO platform.index_progress
              (placement_bucket,tenant_id,generation_id,item_id,projection_revision,canonical_revision,
               incarnation,materialization_hash,indexed_at)
              VALUES (0,:tenant,:generation,'item',1,1,:incarnation,:hash,now())"""),
            values,
        )
        visible_at = c.execute(
            text("""INSERT INTO platform.visibility_progress
              (placement_bucket,tenant_id,generation_id,item_id,projection_revision,canonical_revision,
               incarnation,materialization_hash,document_hash,visible_at)
              VALUES (0,:tenant,:generation,'item',1,1,:incarnation,:hash,:hash,now())
              RETURNING visible_at"""),
            values,
        ).scalar_one()
        c.execute(
            text("""UPDATE platform.kafka_event SET handled_at=clock_timestamp(),searchable_at=NULL
              WHERE tenant_id=:tenant"""),
            values,
        )
    command.upgrade(config, "0078")
    assert events(f)[0]["searchable_at"] == visible_at
    command.downgrade(config, "0077")
    assert events(f)[0]["searchable_at"] == visible_at
    with f["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.kafka_event SET incarnation=:inc,searchable_at=NULL
              WHERE tenant_id=:tenant AND origin='index'"""),
            {"tenant": tenant, "inc": uuid4()},
        )
    command.upgrade(config, "0078")
    assert events(f)[0]["searchable_at"] is None
    # Re-establish matching proof before running the current health assessment.
    change_incarnation = text("""UPDATE platform.kafka_event SET incarnation=:inc,searchable_at=NULL
      WHERE tenant_id=:tenant AND origin='index'""")
    revisit_proof = text("""UPDATE platform.visibility_progress SET visible_at=visible_at
      WHERE tenant_id=:tenant""")
    with f["admin"].begin() as c:
        c.execute(change_incarnation, {"tenant": tenant, "inc": values["incarnation"]})
        c.execute(revisit_proof, values)
    command.upgrade(config, "head")
    assert events(f)[0]["searchable_at"] == visible_at
    report = health(f["worker"], tenant)
    assert report["historical_visibility_samples"] == 1
    assert report["delivery_backlog"] == report["visibility_backlog"] == 0
    assert report["freshness_samples"] == 0
    assert report["mutation_to_searchable_seconds"] is None
    with f["admin"].begin() as c:
        c.execute(change_incarnation, {"tenant": tenant, "inc": uuid4()})
        c.execute(revisit_proof, values)
    assert events(f)[0]["searchable_at"] is None
    report = health(f["worker"], tenant)
    assert report["resolved_without_visibility"] == 1
    assert report["delivery_backlog"] == report["visibility_backlog"] == 0


def test_index_timing_inherits_mutation_scope_and_excludes_unlinked_rebuilds(indexing):
    from test_indexing import generation

    f = indexing
    tenant = f["tenants"][0]
    generation(f)
    assert post(f, body()).status_code == 202
    with f["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.kafka_event SET timing_origin='historical_or_unlinked'
              WHERE tenant_id=:t AND origin='projection'"""),
            {"t": tenant},
        )
    old = next(e for e in events(f) if e["origin"] == "projection")
    assert process_event(
        f["worker"], f["adapter"], f["settings"], CatalogEvent.from_row(old), "old"
    )
    indexed = next(e for e in events(f) if e["origin"] == "index")
    assert indexed["timing_origin"] == "historical_or_unlinked"
    assert (
        post(f, body(event_id="fresh", entity={"type": "item", "id": "fresh"})).status_code == 202
    )
    new = next(e for e in events(f) if e["origin"] == "projection" and e["entity_id"] == "fresh")
    assert process_event(
        f["worker"], f["adapter"], f["settings"], CatalogEvent.from_row(new), "fresh"
    )
    indexed = next(e for e in events(f) if e["origin"] == "index" and e["entity_id"] == "fresh")
    assert indexed["timing_origin"] == "durable_intent_creation_before_commit"
    # A later lifecycle generation seeds existing materializations, without a
    # new catalog mutation or its causal transaction-local projection parent.
    from search_platform.indexing.generations import seed

    rebuilt = generation(f)
    seed(f["worker"], tenant, rebuilt)
    rebuilding = [
        e
        for e in events(f)
        if e["origin"] == "index" and e["intent"]["generation_id"] == str(rebuilt)
    ]
    assert rebuilding and all(e["timing_origin"] == "historical_or_unlinked" for e in rebuilding)


def test_suppression_is_authoritative_without_indexing(indexing):
    f = indexing
    populated(f)
    f["client"].app.state.settings.search_indexed_enabled = True
    try:
        initial = search(f, {"q": "shared", "size": 1})
        assert initial.status_code == 200, initial.text
        with f["admin"].begin() as c:
            c.execute(
                text(
                    "INSERT INTO platform.indexed_search_security(tenant_id,suppressed_items) VALUES(:tenant,ARRAY['a'])"
                ),
                {"tenant": f["tenants"][0]},
            )
        response = search(f, {"q": "shared", "size": 4, "facets": ["identifier"]})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["item_total"] == 2
        assert "a" not in {item["item_id"] for item in result["items"]}
        stale = search(f, {"q": "shared", "size": 1, "cursor": initial.json()["next_cursor"]})
        assert stale.status_code == 409
    finally:
        f["client"].app.state.settings.search_indexed_enabled = False


def test_broker_retention_gap_republishes_only_unfinished_stable_events(projection):
    from search_platform.events.store import recover_expired_delivery

    f = projection
    assert post(f, body()).status_code == 202
    row = claim_delivery(f["worker"], f["tenants"][0])
    delivery_result(f["worker"], row, 1, 11)
    assert recover_expired_delivery(f["worker"], f["tenants"][0], {1: 11}) == 0
    assert recover_expired_delivery(f["worker"], f["tenants"][0], {1: 12}) == 1
    restored = events(f)[0]
    assert restored["event_id"] == row["event_id"]
    assert restored["delivered_at"] is None and restored["offset_id"] is None
    assert restored["handled_at"] is None
    assert process_event(
        f["worker"], Mock(), f["settings"], CatalogEvent.from_row(restored), "recover"
    )
    assert recover_expired_delivery(f["worker"], f["tenants"][0], {1: 999}) == 0


def test_kafka_handlers_cover_active_and_building_generations_and_late_recreate(indexing):
    from generation_test_support import activate_legacy_fixture
    from test_indexing import generation
    from test_mutation_lifecycle import mutation
    from test_publication import publication

    from search_platform.indexing.document import index_name
    from search_platform.indexing.visibility import claim as visibility_claim
    from search_platform.indexing.visibility import process as visibility_process

    f = indexing
    tenant = f["tenants"][0]
    first = generation(f)
    accepted = post(f, body())
    assert accepted.status_code == 202
    assert publication(f, 0, ["same-item"]).status_code == 202

    def drain():
        for _ in range(40):
            pending = [row for row in events(f) if row["handled_at"] is None]
            if not pending:
                return
            assert any(
                process_event(
                    f["worker"],
                    f["adapter"],
                    f["settings"],
                    CatalogEvent.from_row(row),
                    "lifecycle",
                )
                for row in pending
            )
        pytest.fail("bounded Kafka handler convergence did not complete")

    drain()
    f["adapter"].refresh(index_name(first))
    while work := visibility_claim(f["worker"], tenant, "visibility"):
        assert visibility_process(f["worker"], f["adapter"], work)
    activate_legacy_fixture(f["admin"], tenant, first)
    second = generation(f)
    drain()
    old = f["adapter"].get(first, tenant, "same-item")["_source"]
    with f["admin"].connect() as c:
        state = c.execute(
            text(
                "SELECT jsonb_build_object('entity',jsonb_build_object('incarnation',incarnation),'result',jsonb_build_object('head_revision',head_revision,'domain_revision',domain_revision)) FROM platform.canonical_item WHERE tenant_id=:tenant"
            ),
            {"tenant": tenant},
        ).scalar_one()
    deleted = post(f, mutation("delete", state, event="kafka-delete"))
    assert deleted.status_code == 202, deleted.text
    drain()
    for target in (first, second):
        assert f["adapter"].get(target, tenant, "same-item")["_source"]["lifecycle"] == "tombstoned"
        f["adapter"].write_named(index_name(target), old)
        assert f["adapter"].get(target, tenant, "same-item")["_source"]["searchable"] is False
    recreated = post(
        f, mutation("recreate", deleted.json(), event="kafka-recreate", title="New incarnation")
    )
    assert recreated.status_code == 202, recreated.text
    drain()
    for target in (first, second):
        current = f["adapter"].get(target, tenant, "same-item")["_source"]
        assert current["incarnation"] != old["incarnation"]
        assert current["title"] == "New incarnation" and current["lifecycle"] == "unpublished"
        f["adapter"].write_named(index_name(target), old)
        assert f["adapter"].get(target, tenant, "same-item")["_source"] == current


@pytest.mark.skipif(os.environ.get("KAFKA_TEST_ENABLED") != "1", reason="real broker required")
def test_publisher_crash_after_broker_ack_replays_same_event_without_duplicate_projection(
    projection,
):
    import subprocess
    import sys
    import time
    from uuid import uuid4

    from search_platform.events.broker import consumer, producer, publish
    from search_platform.events.worker import handle_message

    f = projection
    tenant = f["tenants"][0]
    assert post(f, body()).status_code == 202
    child = """
import os,sys
from pydantic import SecretStr
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.events.store import claim_delivery
from search_platform.events.schema import CatalogEvent
from search_platform.events.broker import producer,publish
cfg=Settings(database_url=SecretStr(os.environ['TEST_WORKER_URL']))
engine=build_engine(cfg)
row=claim_delivery(engine,sys.argv[1])
assert row is not None
item=CatalogEvent.from_row(row)
p=producer(cfg)
publish(p,cfg.kafka_catalog_topic,item.partition_key(),item.model_dump_json().encode())
os._exit(23)
"""
    crashed = subprocess.run([sys.executable, "-c", child, tenant], capture_output=True, timeout=25)
    assert crashed.returncode == 23, crashed.stderr.decode()
    before = events(f)[0]
    assert before["delivered_at"] is None and before["lease_token"] is not None
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.kafka_event SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": tenant},
        )
    replayed = claim_delivery(f["worker"], tenant)
    assert (
        replayed["event_id"] == before["event_id"]
        and replayed["lease_token"] != before["lease_token"]
    )
    item = CatalogEvent.from_row(replayed)
    cfg = f["settings"].model_copy(update={"kafka_consumer_group": "lost-ack-" + uuid4().hex})
    p, c = producer(cfg), consumer(cfg)
    try:
        partition, offset = publish(
            p, cfg.kafka_catalog_topic, item.partition_key(), item.model_dump_json().encode()
        )
        delivery_result(f["worker"], replayed, partition, offset)
        c.subscribe([cfg.kafka_catalog_topic])
        seen = 0
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and seen < 2:
            message = c.poll(1)
            if (
                message is not None
                and not message.error()
                and message.value() == item.model_dump_json().encode()
            ):
                assert handle_message(c, p, f["worker"], Mock(), cfg, message, "lost-ack")
                seen += 1
        assert seen == 2
        assert events(f)[0]["handled_at"] is not None
        with f["admin"].connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT projection_revision FROM platform.item_materialization WHERE tenant_id=:tenant"
                    ),
                    {"tenant": tenant},
                ).scalar_one()
                == 1
            )
    finally:
        c.close()
        p.flush(12)


@pytest.mark.skipif(os.environ.get("KAFKA_TEST_ENABLED") != "1", reason="real broker required")
def test_live_group_lag_probe_matches_committed_broker_watermarks():
    from uuid import uuid4

    from confluent_kafka import TopicPartition

    from search_platform.configuration.settings import Settings
    from search_platform.events.broker import consumer
    from search_platform.events.operations import kafka_lag

    cfg = Settings().model_copy(update={"kafka_consumer_group": "lag-qualification-" + uuid4().hex})
    c = consumer(cfg)
    try:
        metadata = c.list_topics(cfg.kafka_catalog_topic, timeout=5)
        positions = []
        for partition in metadata.topics[cfg.kafka_catalog_topic].partitions:
            value = TopicPartition(cfg.kafka_catalog_topic, partition)
            _, high = c.get_watermark_offsets(value, timeout=5, cached=False)
            positions.append(TopicPartition(cfg.kafka_catalog_topic, partition, high))
        # This isolated diagnostics group owns no application processing. Commit
        # its observed end positions solely to verify actual group-lag reporting.
        c.commit(offsets=positions, asynchronous=False)
        result = kafka_lag(cfg)
        assert result["status"] == "known" and result["lag"] == 0
        assert {p["partition_id"]: p["committed_offset"] for p in result["partitions"]} == {
            p.partition: p.offset for p in positions
        }
    finally:
        c.close()
