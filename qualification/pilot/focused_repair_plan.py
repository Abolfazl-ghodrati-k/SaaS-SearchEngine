"""Read-only real-role identity lookup plans for reconciliation projection repair."""

import argparse
import json
import os
import time

from common import ROOT, admin_engine, load_state, save
from sqlalchemy import create_engine, text

from search_platform.projection.store import worker_transaction


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    args = parser.parse_args()
    output = "focused-repair-plan-" + args.label + ".json"
    assert not (ROOT / output).exists()
    admin = admin_engine()
    worker = create_engine(os.environ["TEST_WORKER_URL"])
    reports = []
    try:
        for customer in load_state()["customers"]:
            with admin.connect() as c:
                work = dict(
                    c.execute(
                        text(
                            "SELECT * FROM platform.reconciliation_work WHERE tenant_id=:t AND state='quarantined' ORDER BY item_id LIMIT 1"
                        ),
                        {"t": customer["tenant"]},
                    )
                    .mappings()
                    .one()
                )
            for bucket in (False, True):
                with worker_transaction(worker, customer["tenant"]) as c:
                    c.execute(text("SET TRANSACTION READ ONLY"))
                    query = "SELECT 1 FROM platform.outbox WHERE tenant_id=:tenant_id AND item_id=:item_id AND incarnation=:incarnation AND target_head_revision>=:canonical_head_revision AND state IN ('completed','superseded')"
                    if bucket:
                        query += " AND placement_bucket=:placement_bucket"
                    began = time.perf_counter()
                    plan = c.execute(
                        text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + query), work
                    ).scalar_one()
                    reports.append(
                        {
                            "tenant": customer["tenant"],
                            "bucket_predicate": bucket,
                            "client_ms": (time.perf_counter() - began) * 1000,
                            "plan": plan,
                        }
                    )
                save(output, reports)
    finally:
        admin.dispose()
        worker.dispose()
    print(
        json.dumps(
            [
                {
                    "tenant": r["tenant"],
                    "bucket": r["bucket_predicate"],
                    "client_ms": r["client_ms"],
                    "execution_ms": r["plan"][0]["Execution Time"],
                }
                for r in reports
            ]
        )
    )


if __name__ == "__main__":
    main()
