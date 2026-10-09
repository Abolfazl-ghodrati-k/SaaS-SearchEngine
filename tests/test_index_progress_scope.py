"""An index acknowledgment updates its root, while topology changes refresh all."""

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_indexing import generation, take
from test_indexing import indexing as indexing
from test_projection import claim, finish
from test_projection import projection as projection

from search_platform.indexing.store import process


def test_index_acknowledgment_does_not_rewrite_unrelated_materializations(indexing):
    f = indexing
    generation(f)
    for identifier in ("a", "b"):
        response = post(
            f, body(event_id="create-" + identifier, entity={"type": "item", "id": identifier})
        )
        assert response.status_code == 202, response.text
        finish(f, claim(f))
    work = take(f)
    other = next(identifier for identifier in ("a", "b") if identifier != work["item_id"])
    with f["admin"].connect() as c:
        before = c.execute(
            text(
                "SELECT ctid::text,content_hash FROM platform.item_materialization WHERE tenant_id=:t AND item_id=:i"
            ),
            dict(t=f["tenants"][0], i=other),
        ).one()
    assert process(f["worker"], f["adapter"], work)
    with f["admin"].connect() as c:
        after = c.execute(
            text(
                "SELECT ctid::text,content_hash FROM platform.item_materialization WHERE tenant_id=:t AND item_id=:i"
            ),
            dict(t=f["tenants"][0], i=other),
        ).one()
        states = dict(
            c.execute(
                text(
                    "SELECT item_id,indexing_state FROM platform.item_materialization WHERE tenant_id=:t"
                ),
                dict(t=f["tenants"][0]),
            ).all()
        )
    assert after == before, (
        "Completing one root must not perform a tenant-wide materialization UPDATE"
    )
    assert states[work["item_id"]] == "indexed" and states[other] == "pending"


def test_materialization_lookup_upgrade_preserves_work_and_foreign_key_enforcement(indexing):
    f = indexing
    generation(f)
    assert post(f).status_code == 202
    finish(f, claim(f))
    assert process(f["worker"], f["adapter"], take(f))
    spec = importlib.util.spec_from_file_location(
        "materialization_lookup_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0061_materialization_reference_lookup.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with f["admin"].connect() as c:
        transaction = c.begin()
        try:
            security = text("""SELECT oid,relowner,relacl::text,relrowsecurity,relforcerowsecurity
                FROM pg_class WHERE oid IN ('platform.index_work'::regclass,'platform.index_progress'::regclass)
                ORDER BY oid""")
            before_security = c.execute(security).all()
            inventory = {}
            for table in ("item_materialization", "index_progress", "index_work"):
                inventory[table] = (
                    c.execute(
                        text(f"SELECT row_to_json(t) FROM platform.{table} t WHERE tenant_id=:t"),
                        {"t": f["tenants"][0]},
                    )
                    .scalars()
                    .all()
                )
            with Operations.context(MigrationContext.configure(c)):
                migration.downgrade()
                migration.upgrade()
            assert c.execute(security).all() == before_security
            assert (
                c.execute(
                    text("""SELECT count(*) FROM pg_index WHERE
                indexrelid IN ('platform.index_progress_materialization_lookup'::regclass,
                              'platform.index_work_materialization_lookup'::regclass)
                AND indisvalid AND NOT indisunique""")
                ).scalar_one()
                == 2
            )
            for table, rows in inventory.items():
                assert (
                    c.execute(
                        text(f"SELECT row_to_json(t) FROM platform.{table} t WHERE tenant_id=:t"),
                        {"t": f["tenants"][0]},
                    )
                    .scalars()
                    .all()
                    == rows
                )
            with pytest.raises(DBAPIError, match="foreign key constraint"):
                with c.begin_nested():
                    c.execute(
                        text("DELETE FROM platform.item_materialization WHERE tenant_id=:t"),
                        {"t": f["tenants"][0]},
                    )
        finally:
            transaction.rollback()
