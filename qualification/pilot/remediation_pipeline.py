"""Profile real canonical rich assembly and worker-role offer/claim plans."""

import cProfile
import io
import json
import os
import pstats
import time
from pathlib import Path

from common import load_state
from sqlalchemy import event, text

from search_platform.catalog.projection import assemble
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.projection.store import worker_transaction


def main():
    output = Path(os.environ.get("REMEDIATION_OUTPUT", "/evidence/remediation"))
    output.mkdir(parents=True, exist_ok=True)
    label = os.environ.get("REMEDIATION_LABEL", "before")
    tenant = load_state()["customers"][0]["tenant"]
    engine = build_engine(
        Settings(database_url=os.environ["TEST_WORKER_URL"], database_pool_size=1)
    )
    calls = []

    @event.listens_for(engine, "before_cursor_execute")
    def before(conn, cursor, statement, parameters, context, executemany):
        context.remediation_start = time.perf_counter()

    @event.listens_for(engine, "after_cursor_execute")
    def after(conn, cursor, statement, parameters, context, executemany):
        calls.append(
            {"statement": statement, "ms": (time.perf_counter() - context.remediation_start) * 1000}
        )

    try:
        with worker_transaction(engine, tenant) as c:
            item = (
                c.execute(
                    text(
                        "SELECT * FROM platform.canonical_item WHERE tenant_id=:tenant AND item_id='PRD-0100'"
                    ),
                    {"tenant": tenant},
                )
                .mappings()
                .one()
            )
            offer = """SELECT i.* FROM platform.catalog_identity i JOIN platform.catalog_offer o
              ON o.tenant_id=i.tenant_id AND o.entity_id=i.entity_id AND i.entity_type='offer'
              WHERE i.tenant_id=:tenant AND i.source_id=:source AND o.item->>'id'=:item
              AND o.item->>'incarnation'=:inc ORDER BY i.entity_id COLLATE "C" LIMIT 65"""
            claim = """SELECT placement_bucket,tenant_id,work_id FROM platform.reconciliation_work
              WHERE tenant_id=:tenant AND state IN ('pending','retry_wait','waiting','processing') AND ((state IN ('pending','retry_wait','waiting')
              AND next_attempt_at<=clock_timestamp()) OR
              (state='processing' AND lease_until<=clock_timestamp()))
              ORDER BY next_attempt_at,item_id,work_id LIMIT 1"""
            plans = {}
            for name, statement in [("offers", offer), ("reconciliation_claim", claim)]:
                plans[name] = c.execute(
                    text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + statement),
                    {
                        "tenant": tenant,
                        "source": item["source_id"],
                        "item": item["item_id"],
                        "inc": str(item["incarnation"]),
                    },
                ).scalar_one()
            plans["role"] = c.execute(text("SELECT current_user")).scalar_one()
            calls.clear()
            profiler = cProfile.Profile()
            profiler.enable()
            start = time.perf_counter()
            for _ in range(10):
                result = assemble(c, item)
                assert result["offers"] and result["dependencies"]
            elapsed = time.perf_counter() - start
            profiler.disable()
            stream = io.StringIO()
            pstats.Stats(profiler, stream=stream).sort_stats("cumulative").print_stats(35)
            (output / f"pipeline-{label}.txt").write_text(stream.getvalue())
            (output / f"pipeline-{label}.json").write_text(
                json.dumps({"plans": plans, "assembly_10_seconds": elapsed, "sql": calls}, indent=2)
            )
            print(
                {
                    "label": label,
                    "assembly_10_seconds": elapsed,
                    "sql_count": len(calls),
                    "plans_ms": {
                        k: v[0]["Execution Time"] for k, v in plans.items() if k != "role"
                    },
                },
                flush=True,
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
