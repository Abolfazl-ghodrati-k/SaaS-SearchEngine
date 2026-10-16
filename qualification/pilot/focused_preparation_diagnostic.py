"""Read-only durable evidence for the retained focused preparation failure."""

import argparse
from datetime import datetime, timezone

from common import admin_engine, load_state, save
from sqlalchemy import text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    args = parser.parse_args()
    assert args.label.replace("-", "").isalnum()
    report = {"at": datetime.now(timezone.utc).isoformat(), "tenants": []}
    engine = admin_engine()
    try:
        for customer in load_state()["customers"]:
            tenant = customer["tenant"]
            row = {"tenant": tenant, "queries": {}}
            queries = {
                "materialization": """SELECT count(*) AS canonical,
                  count(*) FILTER(WHERE m.item_id IS NOT NULL) AS materialized,
                  count(*) FILTER(WHERE m.incarnation=c.incarnation AND
                    m.source_head_revision=c.head_revision AND
                    m.source_domain_revision=c.domain_revision AND
                    m.projection_revision=c.projection_revision AND
                    m.schema_version='item-title-v1' AND
                    m.placement_epoch=t.placement_epoch AND
                    m.document->>'lifecycle'=c.lifecycle) AS rebuild_current
                  FROM platform.canonical_item c
                  JOIN platform.tenant t USING(tenant_id,placement_bucket)
                  LEFT JOIN platform.item_materialization m
                    USING(placement_bucket,tenant_id,item_id)
                  WHERE c.tenant_id=:tenant""",
                "stale_sample": """SELECT c.item_id,c.head_revision,c.domain_revision,
                  c.projection_revision,m.source_head_revision,m.source_domain_revision,
                  m.projection_revision AS materialization_revision,m.schema_version,
                  m.placement_epoch,m.document->>'lifecycle' AS materialization_lifecycle
                  FROM platform.canonical_item c LEFT JOIN platform.item_materialization m
                    USING(placement_bucket,tenant_id,item_id)
                  WHERE c.tenant_id=:tenant AND (m.item_id IS NULL OR
                    m.source_head_revision<>c.head_revision OR
                    m.source_domain_revision<>c.domain_revision OR
                    m.projection_revision<>c.projection_revision)
                  ORDER BY c.item_id LIMIT 12""",
                "generations": "SELECT generation_id,state,epoch,physical_index FROM platform.search_generation WHERE tenant_id=:tenant",
                "rebuild": "SELECT generation_id,status,phase,attempts,processed_count,enqueued_count,populated_count,cursor_item_id,last_error_code,next_attempt_at,lease_until FROM platform.generation_rebuild WHERE tenant_id=:tenant",
            }
            for table in ("outbox", "catalog_fanout", "index_work", "reconciliation_work"):
                with engine.connect() as connection:
                    columns = set(
                        connection.execute(
                            text(
                                "SELECT column_name FROM information_schema.columns WHERE table_schema='platform' AND table_name=:table"
                            ),
                            {"table": table},
                        ).scalars()
                    )
                groups = ["state"] + (["last_error_code"] if "last_error_code" in columns else [])
                counts = ["count(*) AS count"] + (
                    ["max(attempts) AS attempts"] if "attempts" in columns else []
                )
                queries[table] = (
                    "SELECT "
                    + ",".join(groups + counts)
                    + f" FROM platform.{table} WHERE tenant_id=:tenant GROUP BY "
                    + ",".join(groups)
                )
            for label, query in queries.items():
                with engine.begin() as connection:
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    connection.execute(text("SET LOCAL statement_timeout='20s'"))
                    try:
                        row["queries"][label] = [
                            dict(r)
                            for r in connection.execute(text(query), {"tenant": tenant}).mappings()
                        ]
                    except Exception as exc:
                        row["queries"][label] = {"error": type(exc).__name__}
            report["tenants"].append(row)
            save("preparation-diagnostic-" + args.label + ".json", report)
        print(report, flush=True)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
