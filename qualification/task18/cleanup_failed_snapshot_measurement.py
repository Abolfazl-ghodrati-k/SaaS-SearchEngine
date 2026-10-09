"""Remove only the two verified fixtures from the preserved failed measurement."""

import json
import os
from pathlib import Path

from fixture_resources import fixture_resource
from sqlalchemy import create_engine, text
from test_acceptance import cleanup_tenants
from test_snapshot import snapshot_setup

TENANTS = [
    "acceptance-12abaee3-c677-4de5-85d5-8d0127b78a86",
    "acceptance-2033060a-6aa9-4453-97bc-0644a2c75cc8",
]


def main():
    engine = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        with engine.connect() as c:
            before = set(c.execute(text("SELECT tenant_id FROM platform.tenant")).scalars())
            snapshots = c.execute(
                text(
                    "SELECT tenant_id,snapshot_id,status FROM platform.snapshot WHERE tenant_id IN (:a,:b)"
                ),
                dict(a=TENANTS[0], b=TENANTS[1]),
            ).all()
            assert (
                len(snapshots) == 1
                and snapshots[0][0] == TENANTS[0]
                and snapshots[0][1] == "max-snapshot-0"
            )
            assert (
                c.execute(
                    text("SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:t"),
                    dict(t=TENANTS[0]),
                ).scalar_one()
                == 1000
            )
        with fixture_resource(snapshot_setup, dict(admin=engine, tenants=TENANTS)):
            pass
        cleanup_tenants(engine, TENANTS)
        with engine.connect() as c:
            after = set(c.execute(text("SELECT tenant_id FROM platform.tenant")).scalars())
        assert after == before - set(TENANTS)
        result = dict(
            owned_tenants=TENANTS,
            snapshots_removed=1,
            unrelated_tenants_preserved=True,
            original_failure_log_preserved=True,
        )
        Path("/evidence/finish-failed-snapshot-measurement-cleanup.json").write_text(
            json.dumps(result, indent=2)
        )
        print(json.dumps(result), flush=True)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
