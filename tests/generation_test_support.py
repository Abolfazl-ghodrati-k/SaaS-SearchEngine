"""Test-only bootstrap helpers that are not importable from production packages."""

from uuid import UUID

from sqlalchemy import Engine, text

from search_platform.indexing.generations import audit, retire_in_transaction
from search_platform.indexing.store import lock_tenant, refresh_progress
from search_platform.projection.store import worker_transaction


def activate_legacy_fixture(engine: Engine, tenant: str, generation: UUID) -> None:
    """Activate an unmanaged legacy fixture; managed P1 generations are rejected."""
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        params = {"tenant": tenant, "generation": generation}
        managed = connection.execute(
            text("""SELECT 1 FROM platform.generation_rebuild
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            params,
        ).scalar_one_or_none()
        if managed is not None:
            raise ValueError("Managed generations require the safe activation API")
        ready = connection.execute(
            text("""SELECT 1 FROM platform.search_generation g
              WHERE g.tenant_id=:tenant AND g.generation_id=:generation
                AND g.state='building' AND g.seeding_complete
              AND NOT EXISTS (SELECT FROM platform.canonical_item c
                LEFT JOIN platform.item_materialization m
                  USING (placement_bucket,tenant_id,item_id)
                LEFT JOIN platform.index_progress p
                  ON p.placement_bucket=c.placement_bucket AND p.tenant_id=c.tenant_id
                  AND p.item_id=c.item_id AND p.generation_id=g.generation_id
                WHERE c.tenant_id=g.tenant_id AND (m.item_id IS NULL
                  OR m.source_head_revision<c.head_revision OR p.item_id IS NULL
                  OR p.projection_revision<m.projection_revision
                  OR p.incarnation<>c.incarnation))"""),
            params,
        ).scalar_one_or_none()
        if ready is None:
            raise ValueError("Legacy fixture generation is not caught up")
        old = list(
            connection.execute(
                text("""SELECT generation_id FROM platform.search_generation
                  WHERE tenant_id=:tenant AND state='active'"""),
                params,
            ).scalars()
        )
        for previous in old:
            connection.execute(
                text("""UPDATE platform.search_generation SET state='retained',
                  version=version+1,retained_at=clock_timestamp()
                  WHERE tenant_id=:tenant AND generation_id=:previous AND state='active'"""),
                {"tenant": tenant, "previous": previous},
            )
            audit(connection, tenant, previous, "test-fixture")
            retire_in_transaction(connection, tenant, previous)
        connection.execute(
            text("""UPDATE platform.search_generation
              SET state='active',version=version+1,activated_at=clock_timestamp()
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            params,
        )
        audit(connection, tenant, generation, "test-fixture")
        refresh_progress(connection, tenant)


def withdraw_and_retire_legacy_fixture(engine: Engine, tenant: str, generation: UUID) -> None:
    """Test-only empty-serving ABA setup, never a supported production transition.

    Keep bootstrap-history qualification even though active retirement is now
    forbidden: explicitly withdraw the fixture to retained before retiring it.
    """
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        connection.execute(
            text("""UPDATE platform.search_generation SET state='retained',
              version=version+1,retained_at=clock_timestamp()
              WHERE tenant_id=:tenant AND generation_id=:generation AND state='active'"""),
            {"tenant": tenant, "generation": generation},
        )
        audit(connection, tenant, generation, "test-only-withdrawal")
        retire_in_transaction(connection, tenant, generation)
        refresh_progress(connection, tenant)
