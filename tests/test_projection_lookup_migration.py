"""Populated lookup upgrade and downgrade retain the canonical offer body."""

import os
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from test_release_qualification import schema_inventory

from search_platform.infrastructure.local_provision import provision


def test_populated_lookup_upgrade_roundtrip_preserves_canonical_body(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    name = "lookup_migration_" + uuid4().hex
    scratch = create_engine(admin.url.set(database=name))
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    tenant, incarnation = "lookup-upgrade", uuid4()
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
        monkeypatch.setenv("DATABASE_URL", scratch.url.render_as_string(hide_password=False))
        command.upgrade(config, "0068")
        provision(scratch, tenant, "source")
        with scratch.begin() as c:
            c.execute(
                text(
                    "INSERT INTO platform.catalog_identity (tenant_id,source_id,entity_type,entity_id,incarnation,head_revision,domain_revision,lifecycle,authority_generation,scope_epoch) VALUES (:t,'source','offer','offer',:inc,1,1,'active',1,1)"
                ),
                {"t": tenant, "inc": uuid4()},
            )
            c.execute(
                text(
                    "INSERT INTO platform.catalog_offer (tenant_id,source_id,entity_id,item,seller_id,market,condition,price_amount,currency,amount_scale,eligible,valid_until,discount_amount) VALUES (:t,'source','offer',jsonb_build_object('id','item','incarnation',CAST(:inc AS text)),'seller','US','new',1000,'USD',2,true,'2099-01-01',0)"
                ),
                {"t": tenant, "inc": str(incarnation)},
            )
            before = c.execute(
                text("SELECT to_jsonb(o) FROM platform.catalog_offer o")
            ).scalar_one()
        command.upgrade(config, "head")
        with scratch.connect() as c:
            expected = schema_inventory(c)
            after = c.execute(text("SELECT to_jsonb(o) FROM platform.catalog_offer o")).scalar_one()
            assert after.pop("item_id_lookup") == "item"
            assert after.pop("item_incarnation_lookup") == str(incarnation)
            assert after == before
        command.downgrade(config, "0068")
        with scratch.connect() as c:
            assert (
                c.execute(text("SELECT to_jsonb(o) FROM platform.catalog_offer o")).scalar_one()
                == before
            )
        command.upgrade(config, "head")
        with scratch.connect() as c:
            assert schema_inventory(c) == expected
            assert (
                c.execute(text("SELECT item_id_lookup FROM platform.catalog_offer")).scalar_one()
                == "item"
            )
    finally:
        scratch.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
