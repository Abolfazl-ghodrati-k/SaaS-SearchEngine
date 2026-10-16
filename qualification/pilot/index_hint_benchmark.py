"""Compare readiness predicate plans using existing runnable-work indexes."""

import argparse
import hashlib
import statistics
from pathlib import Path

from common import ROOT, admin_engine, load_state, save
from sqlalchemy import text


def query(table, mode):
    due = "state IN ('pending','retry_wait') AND next_attempt_at<=clock_timestamp()"
    expired = "state='processing' AND lease_until<=clock_timestamp()"
    if mode == "before":
        return f"SELECT EXISTS(SELECT FROM platform.{table} WHERE tenant_id=:tenant AND (({due}) OR ({expired})))"
    return f"SELECT EXISTS(SELECT FROM platform.{table} WHERE tenant_id=:tenant AND {due}) OR EXISTS(SELECT FROM platform.{table} WHERE tenant_id=:tenant AND {expired})"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    output = f"index-hint-{args.label}.json"
    assert ROOT.name == "remediation" and not (ROOT / output).exists()
    engine = admin_engine()
    report = {
        "scope": "EXPLAIN ANALYZE diagnostic under forced-RLS search_worker; concurrent S3 preparation. Uses existing indexes, no DDL/claims/writes; not load qualification. Clock and live work may change between executions.",
        "helper_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "reports": [],
        "completed": False,
    }
    try:
        for customer in load_state()["customers"]:
            with engine.connect().execution_options(isolation_level="REPEATABLE READ") as c:
                with c.begin():
                    c.execute(text("SET LOCAL ROLE search_worker"))
                    c.execute(
                        text("SELECT set_config('app.tenant_id',:tenant,true)"),
                        {"tenant": customer["tenant"]},
                    )
                    for table in ("index_work", "visibility_work"):
                        samples = []
                        for repeat in range(args.repeats):
                            modes = (
                                ("before", "candidate")
                                if repeat % 2 == 0
                                else ("candidate", "before")
                            )
                            for mode in modes:
                                statement = query(table, mode)
                                plan = c.execute(
                                    text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + statement),
                                    {"tenant": customer["tenant"]},
                                ).scalar_one()[0]
                                samples.append({"repeat": repeat, "mode": mode, "plan": plan})
                        report["reports"].append(
                            {
                                "tenant": customer["tenant"],
                                "table": table,
                                "queries": {m: query(table, m) for m in ("before", "candidate")},
                                "samples": samples,
                                "median_execution_ms": {
                                    m: statistics.median(
                                        s["plan"]["Execution Time"]
                                        for s in samples
                                        if s["mode"] == m
                                    )
                                    for m in ("before", "candidate")
                                },
                            }
                        )
                        save(output, report)
        report["completed"] = True
        save(output, report)
        print(
            {
                "completed": True,
                "medians": [
                    {k: r[k] for k in ("tenant", "table", "median_execution_ms")}
                    for r in report["reports"]
                ],
            }
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
