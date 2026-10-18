"""Clean the two exact isolated test tenants from the recorded failed probe."""

import os
import sys

sys.path.insert(0, "/app/tests")
sys.path.insert(0, "/qualification/kafka")

from shadow_probe import cleanup_candidate
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from test_acceptance import cleanup_tenants
from test_indexing import cleanup_generation_rows


def main():
    url = make_url(os.environ["TEST_ADMIN_URL"])
    assert url.host == "test-postgres" and url.database == "search_test"
    tenants = [
        "acceptance-f0a8dd80-f42d-4468-8cb5-a7f15baf9622",
        "acceptance-16955b98-40c1-44c2-bd83-5744ecabeb89",
    ]
    engine = create_engine(url)
    f = {"admin": engine, "tenants": tenants}
    try:
        cleanup_candidate(
            f,
            {
                "generation": {"generation_id": "4915510d-b212-4b3a-952e-7249a9ecb15a"},
                "plan_id": "shadow-probe-plan",
                "analysis_id": "shadow-probe-analysis",
                "baseline_id": "shadow-probe-baseline",
            },
        )
        cleanup_generation_rows(f)
        with engine.begin() as c:
            for table in ("projection_transition", "item_materialization"):
                c.execute(
                    text(f"DELETE FROM platform.{table} WHERE tenant_id IN (:a,:b)"),
                    {"a": tenants[0], "b": tenants[1]},
                )
        cleanup_tenants(engine, tenants)
        print(
            "Exact failed test fixtures removed; retained pilot database not accessed", flush=True
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
