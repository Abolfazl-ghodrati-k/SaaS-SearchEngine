"""Remove only the two UUID fixtures recorded in the failed retained-service suite."""

import json
import os

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from test_acceptance import cleanup_tenants

TENANTS = [
    "acceptance-77ce51be-78a9-46a9-aa6b-2ed94ab78317",
    "acceptance-8768bdb4-b768-4071-a27d-44084b700760",
]


def main():
    url = make_url(os.environ["TEST_ADMIN_URL"])
    assert url.host == "postgres" and url.database == "search"
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            rows = (
                connection.execute(
                    text(
                        "SELECT tenant_id FROM platform.tenant WHERE tenant_id IN (:a,:b) ORDER BY tenant_id FOR UPDATE"
                    ),
                    {"a": TENANTS[0], "b": TENANTS[1]},
                )
                .scalars()
                .all()
            )
            assert set(rows) == set(TENANTS), rows
            detail = (
                connection.execute(
                    text(
                        "SELECT to_jsonb(a) FROM platform.snapshot_apply a WHERE tenant_id IN (:a,:b)"
                    ),
                    {"a": TENANTS[0], "b": TENANTS[1]},
                )
                .scalars()
                .all()
            )
            print(
                json.dumps({"exact_test_tenants": rows, "snapshot_apply_before_cleanup": detail}),
                flush=True,
            )
            for table in ("snapshot_apply", "snapshot_item", "snapshot_chunk", "snapshot"):
                connection.execute(
                    text(f"DELETE FROM platform.{table} WHERE tenant_id IN (:a,:b)"),
                    {"a": TENANTS[0], "b": TENANTS[1]},
                )
        cleanup_tenants(engine, TENANTS)
    finally:
        engine.dispose()
    print("Removed only the two recorded failed test fixtures", flush=True)


if __name__ == "__main__":
    main()
