"""Read-only bounded queue and canonical-coverage diagnostic for the owned pilot."""

import argparse
import hashlib
from datetime import datetime, timezone
from pathlib import Path

from common import ROOT, admin_engine, load_state, save
from sqlalchemy import text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    args = parser.parse_args()
    output = f"propagation-backlog-{args.label}.json"
    assert ROOT.name == "remediation" and not (ROOT / output).exists()
    engine = admin_engine()
    report = {
        "at": datetime.now(timezone.utc).isoformat(),
        "scope": "read-only live pilot queue snapshot; no claims, changes or throughput qualification",
        "helper_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "tenants": [],
    }
    try:
        for customer in load_state()["customers"]:
            with engine.connect() as c, c.begin():
                c.execute(text("SET TRANSACTION READ ONLY"))
                c.execute(text("SET LOCAL statement_timeout='20s'"))
                parameters = {"tenant": customer["tenant"]}
                row = {"tenant": customer["tenant"], "queues": {}}
                for table in (
                    "outbox",
                    "catalog_fanout",
                    "index_work",
                    "visibility_work",
                    "reconciliation_work",
                ):
                    row["queues"][table] = [
                        dict(value)
                        for value in c.execute(
                            text(
                                f"SELECT state,count(*) AS count FROM platform.{table} WHERE tenant_id=:tenant GROUP BY state ORDER BY state"
                            ),
                            parameters,
                        ).mappings()
                    ]
                row["outbox_pending_origins"] = [
                    dict(value)
                    for value in c.execute(
                        text("""SELECT receipt_id IS NOT NULL AS receipt_origin,
                        publication_id IS NOT NULL AS publication_origin,
                        reconciliation_id IS NOT NULL AS reconciliation_origin,
                        catalog_fanout_id IS NOT NULL AS catalog_fanout_origin,
                        count(*) AS count,count(DISTINCT item_id) AS distinct_items,
                        min(created_at) AS oldest,max(created_at) AS newest
                        FROM platform.outbox WHERE tenant_id=:tenant AND state IN ('pending','retry_wait','processing')
                        GROUP BY 1,2,3,4 ORDER BY 1,2,3,4"""),
                        parameters,
                    ).mappings()
                ]
                row["reconciliation_quarantine_reasons"] = [
                    dict(value)
                    for value in c.execute(
                        text("""SELECT reason,last_error_code,count(*) AS count FROM platform.reconciliation_work
                        WHERE tenant_id=:tenant AND state='quarantined' GROUP BY reason,last_error_code ORDER BY reason,last_error_code"""),
                        parameters,
                    ).mappings()
                ]
                row["outbox_retry_reasons"] = [
                    dict(value)
                    for value in c.execute(
                        text("""SELECT last_error_code,count(*) AS count,max(attempts) AS max_attempts FROM platform.outbox
                        WHERE tenant_id=:tenant AND state='retry_wait' GROUP BY last_error_code ORDER BY last_error_code"""),
                        parameters,
                    ).mappings()
                ]
                report["tenants"].append(row)
                save(output, report)
        report["completed"] = True
        save(output, report)
        print({"completed": True, "tenants": len(report["tenants"]), "output": output})
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
