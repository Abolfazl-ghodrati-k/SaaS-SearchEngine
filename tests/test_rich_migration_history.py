"""Historical downgrade guards preserve authority and version evidence."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_release_qualification import schema_inventory

from search_platform.infrastructure.local_provision import provision

TENANT = "rich-migration-history"


def seed_history(engine, revision):
    """Persist the minimum valid evidence using only the target revision's schema."""
    principal, version = provision(engine, TENANT, "source")
    if revision == "0055":
        provision(engine, TENANT, "second")
        return "ownership_scope"

    params = {"tenant": TENANT, "id": uuid4(), "related": uuid4()}
    with engine.begin() as connection:
        if revision == "0042":
            connection.execute(
                text("""INSERT INTO platform.snapshot
                  (placement_bucket,tenant_id,source_id,snapshot_id,scope_id,authority_generation,
                   scope_epoch,create_hash,status,expected_chunk_count,expected_item_count,
                   manifest_hash,completed_at,expected_mutation_revision)
                  VALUES (0,:tenant,'source','snapshot','items',1,1,'sha256:'||repeat('a',64),
                          'ready',0,0,'sha256:'||repeat('b',64),clock_timestamp(),0)"""),
                params,
            )
            connection.execute(
                text("""INSERT INTO platform.snapshot_publication
                  (placement_bucket,tenant_id,source_id,snapshot_id,scope_id,old_epoch,new_epoch,
                   changed_count,published_count)
                  VALUES (0,:tenant,'source','snapshot','items',1,2,0,0)"""),
                params,
            )
            return "snapshot_publication"
        if revision in {"0043", "0044", "0056"}:
            entity_type = "offer" if revision == "0056" else "brand"
            connection.execute(
                text("""INSERT INTO platform.catalog_identity
                  (tenant_id,source_id,entity_type,entity_id,incarnation,head_revision,
                   domain_revision,lifecycle,authority_generation,scope_epoch)
                  VALUES (:tenant,'source',:entity,:entity,:id,1,1,'active',1,1)"""),
                params | {"entity": entity_type},
            )
            if revision == "0043":
                return "catalog_identity"
            connection.execute(
                text("""INSERT INTO platform.canonical_item
                  (placement_bucket,tenant_id,source_id,item_id,incarnation,head_revision,
                   domain_revision,metadata,scope_id,authority_generation,scope_epoch,created_at)
                  VALUES (0,:tenant,'source','item',:related,1,1,'{}','items',1,1,clock_timestamp())"""),
                params,
            )
            if revision == "0056":
                connection.execute(
                    text("""INSERT INTO platform.catalog_offer
                      (tenant_id,source_id,entity_id,item,seller_id,market,condition,price_amount,
                       currency,amount_scale,eligible,valid_until,discount_amount,delivery_minutes)
                      VALUES (:tenant,'source','offer',jsonb_build_object('id','item','incarnation',CAST(:related AS text)),
                              'seller','US','new',1000,'USD',2,true,'2099-01-01',0,60)"""),
                    params,
                )
                return "catalog_offer"
            connection.execute(
                text("""INSERT INTO platform.catalog_fanout
                  (tenant_id,source_id,work_id,root_work,entity_type,entity_id)
                  VALUES (:tenant,'source',:id,:id,'brand','brand')"""),
                params,
            )
            connection.execute(
                text("""INSERT INTO platform.outbox
                  (placement_bucket,tenant_id,source_id,work_id,catalog_fanout_id,kind,item_id,
                   incarnation,target_head_revision,placement_epoch,created_at)
                  VALUES (0,:tenant,'source',gen_random_uuid(),:id,'item_projection_requested',
                          'item',:related,1,1,clock_timestamp())"""),
                params,
            )
            return "outbox"
        if revision == "0045":
            connection.execute(
                text("""INSERT INTO platform.catalog_object
                  (tenant_id,source_id,object_id,checksum,byte_count)
                  VALUES (:tenant,'source',:id,repeat('a',64),1)"""),
                params,
            )
            return "catalog_object"
        if revision in ("0049", "0051"):
            table = "native_item_version" if revision == "0049" else "native_catalog_version"
            columns = "item_id" if revision == "0049" else "entity_type,entity_id"
            values = "'item'" if revision == "0049" else "'brand','brand'"
            connection.execute(
                text(f"""INSERT INTO platform.{table}
                  (tenant_id,source_id,{columns},domain,authority_generation,scope_epoch,source_version)
                  VALUES (:tenant,'source',{values},'metadata',1,1,7)"""),
                params,
            )
            return table
        if revision == "0053":
            connection.execute(
                text("""INSERT INTO platform.source_search_policy (tenant_id,source_id,admitted,reason)
                  VALUES (:tenant,'source',false,'canary')"""),
                params,
            )
            return "source_search_policy"
        if revision == "0057":
            connection.execute(text("UPDATE platform.search_budget_policy SET tenant_capacity=17"))
            return "search_budget_policy"
        assert revision == "0068"
        connection.execute(
            text("""INSERT INTO platform.exact_search_snapshot
              (tenant_id,source_id,token_hash,principal_id,credential_version,reserved_bytes,
               created_at,expires_at)
              VALUES (:tenant,'source',repeat('a',64),:principal,:version,2097152,
                      now(),now()+interval '600 seconds')"""),
            params | {"principal": principal, "version": version},
        )
        return "exact_search_snapshot"


def history_rows(connection, table):
    return (
        connection.execute(
            text(f"SELECT to_jsonb(evidence)::text FROM platform.{table} evidence ORDER BY 1")
        )
        .scalars()
        .all()
    )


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
    name = "rich_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=name))
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
        # Test the advertised historical boundary directly. 0090 must still
        # refuse crossing from current head into the historical migration chain.
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, revision)
        evidence_table = seed_history(isolated, revision)
        with isolated.connect() as c:
            before = schema_inventory(c)
            evidence = history_rows(c, evidence_table)
            assert evidence
        previous = f"{int(revision) - 1:04d}"
        with pytest.raises(DBAPIError, match=reason):
            command.downgrade(config, previous)
        with isolated.connect() as c:
            assert (
                c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == revision
            )
            assert schema_inventory(c) == before
            assert history_rows(c, evidence_table) == evidence
        if revision == "0068":
            # A tighter operator policy also blocks downgrade without live snapshots.
            with isolated.begin() as c:
                c.execute(text("DELETE FROM platform.exact_search_snapshot"))
                c.execute(text("UPDATE platform.exact_snapshot_policy SET max_cursor_seconds=120"))
                policy = history_rows(c, "exact_snapshot_policy")
            with pytest.raises(DBAPIError, match=reason):
                command.downgrade(config, previous)
            with isolated.connect() as c:
                assert (
                    c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    == revision
                )
                assert schema_inventory(c) == before
                assert history_rows(c, "exact_snapshot_policy") == policy
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
