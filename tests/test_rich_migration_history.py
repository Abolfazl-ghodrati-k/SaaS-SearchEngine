"""Populated downgrade attempts preserve new authority and version history."""

import os
from contextlib import ExitStack, contextmanager
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from test_acceptance import body, post, setup
from test_atomic_snapshot_publication import commit
from test_bulk_object_import import prepare
from test_release_qualification import schema_inventory
from test_rich_catalog import send
from test_snapshot_apply import ready

from search_platform.infrastructure.database import SCHEMA_REVISION
from search_platform.infrastructure.local_provision import provision


@pytest.mark.parametrize(
    "revision,reason",
    [
        ("0042", "Atomic snapshot authority history"),
        ("0043", "Rich catalog incarnations"),
        ("0044", "Retain catalog projection evidence"),
        ("0045", "Retain import and offer-set evidence"),
        ("0049", "Retain native source version floors"),
        ("0051", "Retain native catalog domain floors"),
        ("0053", "Retain restricted traffic policy"),
        ("0055", "Retain independent source scope history"),
        ("0056", "Retain offer fulfillment history"),
        ("0057", "Retain active search leases or operator admission policy"),
        ("0068", "Retain live long-lived snapshots or operator lifetime policy"),
    ],
)
def test_populated_downgrade_is_atomic_and_refuses_history_loss(monkeypatch, revision, reason):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    application_url = make_url(os.environ["DATABASE_URL"])
    name = "rich_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=name))
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
        for variable in ("DATABASE_URL", "TEST_ADMIN_URL", "TEST_WORKER_URL"):
            url = make_url(os.environ[variable]).set(database=name)
            monkeypatch.setenv(variable, url.render_as_string(hide_password=False))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "head")
        app_url = application_url.set(database=name)
        monkeypatch.setenv("DATABASE_URL", app_url.render_as_string(hide_password=False))
        with ExitStack() as stack:
            f = stack.enter_context(contextmanager(setup.__wrapped__)())
            from test_snapshot import snapshot_setup

            stack.enter_context(contextmanager(snapshot_setup.__wrapped__)(f))
            tenant = f["tenants"][0]
            if revision == "0068":
                from search_platform.search.exact_snapshot import reserve
                from search_platform.tenancy.authentication import verify_bearer

                configured = f["settings"].model_copy(
                    update={"search_snapshot_bytes": 2097152, "search_cursor_seconds": 600}
                )
                own = verify_bearer("Bearer " + f["tokens"][0], configured)
                reserve(f["runtime"], configured, own, "a" * 64)
            elif revision == "0042":
                ready(f, [])
                assert commit(f).status_code == 200
            elif revision == "0043":
                assert send(f).status_code == 202
            elif revision == "0044":
                assert post(f).status_code == 202
                # Transport capture now requires every fanout intent to have
                # canonical ownership. Preserve the downgrade-history assertion
                # using a valid brand rather than an orphan privileged fixture.
                assert send(f).status_code == 202
                work = uuid4()
                with isolated.begin() as c:
                    c.execute(
                        text("""INSERT INTO platform.catalog_fanout
                      (tenant_id,source_id,work_id,root_work,entity_type,entity_id)
                      VALUES(:t,'source',:w,:w,'brand','brand')"""),
                        {"t": tenant, "w": work},
                    )
                    c.execute(
                        text("""UPDATE platform.outbox SET receipt_id=NULL,catalog_fanout_id=:w
                      WHERE tenant_id=:t"""),
                        {"t": tenant, "w": work},
                    )
            elif revision == "0045":
                prepare(f, [body()])
            elif revision in ("0049", "0051"):
                table = "native_item_version" if revision == "0049" else "native_catalog_version"
                columns = "item_id" if revision == "0049" else "entity_type,entity_id"
                values = "'item'" if revision == "0049" else "'brand','brand'"
                with isolated.begin() as c:
                    c.execute(
                        text(f"""INSERT INTO platform.{table}
                      (tenant_id,source_id,{columns},domain,authority_generation,scope_epoch,source_version)
                      VALUES(:t,'source',{values},'metadata',1,1,7)"""),
                        {"t": tenant},
                    )
            elif revision == "0053":
                with isolated.begin() as c:
                    c.execute(
                        text("""INSERT INTO platform.source_search_policy VALUES
                      (:t,'source',false,'canary',clock_timestamp())"""),
                        {"t": tenant},
                    )
            elif revision == "0055":
                provision(isolated, tenant, "second")
            elif revision == "0057":
                with isolated.begin() as c:
                    c.execute(text("UPDATE platform.search_budget_policy SET tenant_capacity=17"))
            else:
                assert post(f).status_code == 202
                state = (
                    f["client"]
                    .get(
                        "/v1/canonical/entities/item/same-item",
                        headers={"Authorization": "Bearer " + f["tokens"][0]},
                    )
                    .json()
                )
                response = send(
                    f,
                    "offer",
                    "offer",
                    payload={
                        "type": "offer",
                        "item": {"id": "same-item", "incarnation": state["entity"]["incarnation"]},
                        "seller_id": "seller",
                        "market": "US",
                        "price_amount": 1000,
                        "currency": "USD",
                        "amount_scale": 2,
                        "valid_until": "2099-01-01T00:00:00Z",
                        "delivery_minutes": 60,
                    },
                )
                assert response.status_code == 202, response.text
            with isolated.connect() as c:
                before = schema_inventory(c)
            monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
            with pytest.raises(DBAPIError, match=reason):
                command.downgrade(config, f"{int(revision) - 1:04d}")
            with isolated.connect() as c:
                assert (
                    c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    == SCHEMA_REVISION
                )
                assert schema_inventory(c) == before
            if revision == "0068":
                # A tighter operator policy also blocks downgrade independently
                # of live issued cursors, preserving its authoritative bound.
                with isolated.begin() as c:
                    c.execute(text("DELETE FROM platform.exact_search_snapshot"))
                    c.execute(
                        text("UPDATE platform.exact_snapshot_policy SET max_cursor_seconds=120")
                    )
                with pytest.raises(DBAPIError, match=reason):
                    command.downgrade(config, "0067")
                with isolated.connect() as c:
                    assert (
                        c.execute(
                            text("SELECT max_cursor_seconds FROM platform.exact_snapshot_policy")
                        ).scalar_one()
                        == 120
                    )
                    assert (
                        c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                        == SCHEMA_REVISION
                    )
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
