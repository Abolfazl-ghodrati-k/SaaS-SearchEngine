"""Explicit operator-controlled generation lifecycle; PostgreSQL owns activation."""

import argparse
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import index_name
from search_platform.indexing.store import enqueue, lock_tenant, refresh_progress
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import worker_transaction


def audit(connection: Connection, tenant: str, generation: UUID, actor: str) -> None:
    connection.execute(
        text("""INSERT INTO platform.generation_transition
        (placement_bucket,tenant_id,generation_id,version,state,actor)
        SELECT placement_bucket,tenant_id,generation_id,version,state,:actor
        FROM platform.search_generation WHERE tenant_id=:tenant AND generation_id=:generation"""),
        {"tenant": tenant, "generation": generation, "actor": actor},
    )


def create(engine: Engine, tenant: str, generation: UUID | None = None) -> UUID:
    generation = generation or uuid4()
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        bucket = connection.execute(
            text("SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:tenant"),
            {"tenant": tenant},
        ).scalar_one()
        connection.execute(
            text("""INSERT INTO platform.search_generation
            (placement_bucket,tenant_id,generation_id,physical_index) VALUES (:bucket,:tenant,:generation,:name)"""),
            {
                "bucket": bucket,
                "tenant": tenant,
                "generation": generation,
                "name": index_name(generation),
            },
        )
        audit(connection, tenant, generation, "operator")
    return generation


def prepare(engine: Engine, adapter: OpenSearch, tenant: str, generation: UUID) -> None:
    with worker_transaction(engine, tenant) as connection:
        state = connection.execute(
            text(
                "SELECT state FROM platform.search_generation WHERE tenant_id=:tenant AND generation_id=:generation"
            ),
            {"tenant": tenant, "generation": generation},
        ).scalar_one()
    if state != "creating":
        return
    adapter.create(generation)
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        changed = connection.execute(
            text("""UPDATE platform.search_generation SET state='building',version=version+1
            WHERE tenant_id=:tenant AND generation_id=:generation AND state='creating' RETURNING 1"""),
            {"tenant": tenant, "generation": generation},
        ).scalar_one_or_none()
        if changed:
            audit(connection, tenant, generation, "indexer")


def seed(engine: Engine, tenant: str, generation: UUID) -> None:
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        row = (
            connection.execute(
                text("""SELECT seed_cursor,seeding_complete,state FROM platform.search_generation
            WHERE tenant_id=:tenant AND generation_id=:generation FOR UPDATE"""),
                {"tenant": tenant, "generation": generation},
            )
            .mappings()
            .one()
        )
        managed = connection.execute(
            text("""SELECT 1 FROM platform.generation_rebuild
            WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": tenant, "generation": generation},
        ).scalar_one_or_none()
        # Older generations keep the legacy materialization seeder.  Once a rebuild
        # job exists, it is the sole baseline controller for that generation.
        if managed is not None:
            return
        if row["state"] != "building" or row["seeding_complete"]:
            return
        items = list(
            connection.execute(
                text("""SELECT item_id FROM platform.item_materialization
            WHERE tenant_id=:tenant AND (CAST(:cursor AS text) IS NULL OR item_id>:cursor)
            ORDER BY item_id LIMIT 64"""),
                {"tenant": tenant, "cursor": row["seed_cursor"]},
            ).scalars()
        )
        for item in items:
            enqueue(connection, tenant, item)
        connection.execute(
            text("""UPDATE platform.search_generation SET seed_cursor=:cursor,seeding_complete=:complete
            WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {
                "tenant": tenant,
                "generation": generation,
                "cursor": items[-1] if items else row["seed_cursor"],
                "complete": len(items) < 64,
            },
        )
        refresh_progress(connection, tenant)


def activate(engine: Engine, tenant: str, generation: UUID) -> None:
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        # Serializes activation with canonical acceptance's existing scope row lock.
        connection.execute(
            text("SELECT 1 FROM platform.ownership_scope WHERE tenant_id=:tenant FOR UPDATE"),
            {"tenant": tenant},
        )
        params = {"tenant": tenant, "generation": generation}
        managed = connection.execute(
            text("""SELECT status FROM platform.generation_rebuild
            WHERE tenant_id=:tenant AND generation_id=:generation FOR UPDATE"""),
            params,
        ).scalar_one_or_none()
        if managed is not None:
            if managed != "rebuilt":
                raise ValueError("Generation baseline rebuild is incomplete")
            catchup = connection.execute(
                text("""SELECT status FROM platform.generation_catchup
                  WHERE tenant_id=:tenant AND generation_id=:generation FOR UPDATE"""),
                params,
            ).scalar_one_or_none()
            if catchup != "caught_up":
                raise ValueError("Generation catch-up is incomplete")
            validation = connection.execute(
                text("""SELECT status FROM platform.generation_validation
                  WHERE tenant_id=:tenant AND generation_id=:generation FOR UPDATE"""),
                params,
            ).scalar_one_or_none()
            if validation != "validated":
                raise ValueError("Generation validation is incomplete")
            raise ValueError("Generation is validated; safe activation is not implemented")
        ready = connection.execute(
            text("""SELECT 1 FROM platform.search_generation g
            WHERE g.tenant_id=:tenant AND g.generation_id=:generation AND g.state='building' AND g.seeding_complete
            AND NOT EXISTS (SELECT FROM platform.canonical_item c
              LEFT JOIN platform.item_materialization m USING (placement_bucket,tenant_id,item_id)
              LEFT JOIN platform.index_progress p ON p.placement_bucket=c.placement_bucket AND p.tenant_id=c.tenant_id
                AND p.item_id=c.item_id AND p.generation_id=g.generation_id
              WHERE c.tenant_id=g.tenant_id AND (m.item_id IS NULL OR m.source_head_revision<c.head_revision
                OR p.item_id IS NULL OR p.projection_revision<m.projection_revision OR p.incarnation<>c.incarnation))"""),
            params,
        ).scalar_one_or_none()
        if ready is None:
            raise ValueError("Generation is not caught up")
        old = list(
            connection.execute(
                text(
                    "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
                ),
                params,
            ).scalars()
        )
        for previous in old:
            retire_in_transaction(connection, tenant, previous)
        connection.execute(
            text(
                "UPDATE platform.search_generation SET state='active',version=version+1,activated_at=clock_timestamp() WHERE tenant_id=:tenant AND generation_id=:generation"
            ),
            params,
        )
        audit(connection, tenant, generation, "operator")
        refresh_progress(connection, tenant)


def retire_in_transaction(connection: Connection, tenant: str, generation: UUID) -> None:
    params = {"tenant": tenant, "generation": generation}
    changed = connection.execute(
        text(
            "UPDATE platform.search_generation SET state='retired',version=version+1,epoch=epoch+1,retired_at=clock_timestamp() WHERE tenant_id=:tenant AND generation_id=:generation AND state<>'retired' RETURNING 1"
        ),
        params,
    ).scalar_one_or_none()
    if changed:
        audit(connection, tenant, generation, "operator")
        connection.execute(
            text("""INSERT INTO platform.visibility_transition
                (placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempt,state,actor,reason)
                SELECT placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempts,
                       'cancelled','operator','generation_retired' FROM platform.visibility_work
                WHERE tenant_id=:tenant AND generation_id=:generation
                  AND state NOT IN ('completed','cancelled')"""),
            params,
        )
        connection.execute(
            text("""UPDATE platform.visibility_work SET state='cancelled',worker_id=NULL,
                lease_token=NULL,lease_until=NULL WHERE tenant_id=:tenant
                AND generation_id=:generation AND state<>'completed'"""),
            params,
        )
        connection.execute(
            text("""INSERT INTO platform.index_transition
                (placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempt,state,actor,reason)
                SELECT placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempts,
                       'cancelled','operator','generation_retired' FROM platform.index_work
                WHERE tenant_id=:tenant AND generation_id=:generation AND state NOT IN ('completed','cancelled')"""),
            params,
        )
        connection.execute(
            text("""UPDATE platform.index_work SET state='cancelled',worker_id=NULL,lease_token=NULL,lease_until=NULL
            WHERE tenant_id=:tenant AND generation_id=:generation AND state<>'completed'"""),
            params,
        )


def retire(engine: Engine, tenant: str, generation: UUID) -> None:
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        retire_in_transaction(connection, tenant, generation)
        refresh_progress(connection, tenant)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["create", "activate", "retire"])
    parser.add_argument("tenant")
    parser.add_argument("--generation", type=UUID)
    args = parser.parse_args()
    engine = build_engine(Settings())
    try:
        if args.action == "create":
            print(create(engine, args.tenant, args.generation))
        elif args.generation is None:
            parser.error("--generation required")
        elif args.action == "activate":
            activate(engine, args.tenant, args.generation)
        else:
            retire(engine, args.tenant, args.generation)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
