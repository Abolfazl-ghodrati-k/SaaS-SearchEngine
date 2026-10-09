"""Pause a real rich fixture for external pg_dump and isolated restore qualification."""

import hashlib
import json
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path

import pytest
from sqlalchemy import text
from test_acceptance import body, setup
from test_bulk_object_import import prepare
from test_indexing import indexing
from test_projection import projection
from test_rich_profile_search import rich

from search_platform.indexing.document import canonical_json


def inventory(connection, tenant):
    tables = (
        connection.execute(
            text("""SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='platform' AND c.relkind IN ('r','p') AND NOT EXISTS(SELECT FROM pg_inherits WHERE inhrelid=c.oid)
      AND EXISTS(SELECT FROM pg_attribute WHERE attrelid=c.oid AND attname='tenant_id') ORDER BY c.relname""")
        )
        .scalars()
        .all()
    )
    result = {}
    for table in tables:
        rows = (
            connection.execute(
                text(f"SELECT to_jsonb(t) FROM platform.{table} t WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            )
            .scalars()
            .all()
        )
        values = sorted(canonical_json(row) for row in rows)
        result[table] = {
            "count": len(values),
            "sha256": hashlib.sha256(canonical_json(values).encode()).hexdigest(),
        }
    return result


def main():
    with ExitStack() as stack:
        f = stack.enter_context(contextmanager(setup.__wrapped__)())
        f = stack.enter_context(contextmanager(projection.__wrapped__)(f))
        f = stack.enter_context(contextmanager(indexing.__wrapped__)(f))
        monkeypatch = pytest.MonkeyPatch()
        stack.callback(monkeypatch.undo)
        import test_capability_parity as parity
        from test_acceptance import post
        from test_generation_recovery import converge as converge_recovery
        from test_generation_recovery import create_c, create_d
        from test_plan_generation_catchup import get_catchup
        from test_plan_generation_validation import finish_validation, get_validation

        original_activation = parity.request_activation
        recovered = [False]

        def activate_with_recovery(fixture):
            if not recovered[0]:
                recovered[0] = True
                c1 = get_catchup(fixture).json()
                d1 = get_validation(fixture).json()
                response = post(
                    fixture,
                    body(
                        event_id="restore-recovery-history",
                        entity={"type": "item", "id": "recovery-history"},
                        payload={"title": "Recovered durable attempt"},
                    ),
                )
                assert response.status_code == 202, response.text
                response = create_c(fixture, c1["catchup_id"])
                assert response.status_code == 202, response.text
                from uuid import UUID

                from test_capability_parity import converge_item

                with fixture["admin"].connect() as connection:
                    target = (
                        connection.execute(
                            text(
                                "SELECT generation_id,physical_index FROM platform.search_generation WHERE tenant_id=:tenant AND generation_plan_id IS NOT NULL AND state='building'"
                            ),
                            {"tenant": fixture["tenants"][0]},
                        )
                        .mappings()
                        .one()
                    )
                converge_item(fixture, UUID(str(target["generation_id"])))
                converge_recovery(fixture, dict(target))
                response = create_d(fixture, response.json()["catchup_id"], d1["validation_id"])
                assert response.status_code == 202, response.text
                assert finish_validation(fixture)["readiness_result"] == "passed"
            return original_activation(fixture)

        monkeypatch.setattr(parity, "request_activation", activate_with_recovery)
        generation, _ = rich(f, monkeypatch)
        prepare(
            f,
            [body(event_id="restore-import", entity={"type": "item", "id": "restore-import"})],
            id="restore-import",
        )
        with f["admin"].connect() as c:
            expected = inventory(c, f["tenants"][0])
        Path("/task18/fixture.json").write_text(
            json.dumps(
                {"tenant": f["tenants"][0], "generation": generation, "inventory": expected},
                indent=2,
            )
        )
        print("RESTORE_FIXTURE_READY", flush=True)
        assert sys.stdin.readline().strip() == "release"
    print("RESTORE_ORIGINAL_FENCED_AND_REMOVED", flush=True)


if __name__ == "__main__":
    main()
