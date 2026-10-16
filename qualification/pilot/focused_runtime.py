"""Read-only owned pilot pressure, acknowledgement and durable queue evidence."""

import argparse
import time
from datetime import datetime, timezone

from common import ROOT, admin_engine, load_state, save
from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.opensearch import OpenSearch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    args = parser.parse_args()
    assert args.label.replace("-", "").isalnum()
    output = "focused-runtime-" + args.label + ".json"
    assert not (ROOT / output).exists()
    report = {
        "at": datetime.now(timezone.utc).isoformat(),
        "scope": "Read-only runtime evidence; not throughput qualification",
        "postgres": {},
        "engine": {},
        "coverage": [],
    }
    engine = admin_engine()
    queries = {
        "activity": "SELECT application_name,state,wait_event_type,wait_event,count(*) AS sessions,max(clock_timestamp()-xact_start)::text AS oldest_transaction,max(clock_timestamp()-query_start)::text AS oldest_query FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() GROUP BY 1,2,3,4",
        "locks": "SELECT mode,granted,count(*) AS count FROM pg_locks GROUP BY 1,2 ORDER BY 1,2",
        "database": "SELECT numbackends,xact_commit,xact_rollback,blks_read,blks_hit,temp_bytes,deadlocks FROM pg_stat_database WHERE datname=current_database()",
        "queue_age": "SELECT tenant_id,state,count(*) AS count,min(created_at) AS oldest,max(attempts) AS maximum_attempts,last_error_code FROM platform.outbox WHERE state IN ('pending','processing','retry_wait') GROUP BY 1,2,6",
        "quarantines": "SELECT tenant_id,last_error_code,reason,count(*) AS count,min(completed_at) AS oldest,max(completed_at) AS newest FROM platform.reconciliation_work WHERE state='quarantined' GROUP BY 1,2,3",
        "quarantine_head_classification": """SELECT w.tenant_id,w.last_error_code,w.reason,
          coalesce(c.incarnation=w.incarnation AND c.head_revision=w.canonical_head_revision,false) AS canonical_identity_current,
          coalesce(g.generation_id=w.generation_id AND g.epoch=w.generation_epoch,false) AS generation_fence_current,
          count(*) AS count FROM platform.reconciliation_work w
          LEFT JOIN platform.canonical_item c USING(placement_bucket,tenant_id,item_id)
          LEFT JOIN platform.search_generation g ON g.tenant_id=w.tenant_id AND g.state='active'
          WHERE w.state='quarantined' GROUP BY 1,2,3,4,5""",
    }
    try:
        # State/lease/failure columns differ across durable work families. Read
        # their actual schema rather than assigning nonexistent retry states.
        with engine.connect() as c:
            for table in (
                "outbox",
                "catalog_fanout",
                "index_work",
                "visibility_work",
                "reconciliation_work",
            ):
                columns = set(
                    c.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns WHERE table_schema='platform' AND table_name=:table"
                        ),
                        {"table": table},
                    ).scalars()
                )
                groups = ["tenant_id", "state"] + [
                    key for key in ("last_error_code", "reason") if key in columns
                ]
                aggregates = ["count(*) AS count"]
                if "attempts" in columns:
                    aggregates.append("max(attempts) AS maximum_attempts")
                if "created_at" in columns:
                    aggregates.append("min(created_at) AS oldest_created_at")
                if "lease_until" in columns:
                    aggregates.append(
                        "count(*) FILTER(WHERE state='processing' AND lease_until<clock_timestamp()) AS expired_leases"
                    )
                if "next_attempt_at" in columns:
                    aggregates.append(
                        "count(*) FILTER(WHERE state IN ('pending','retry_wait','waiting') AND next_attempt_at<=clock_timestamp()) AS due"
                    )
                queries["states_" + table] = (
                    "SELECT "
                    + ",".join(groups + aggregates)
                    + " FROM platform."
                    + table
                    + " GROUP BY "
                    + ",".join(groups)
                )
        for name, query in queries.items():
            began = time.perf_counter()
            with engine.begin() as c:
                c.execute(text("SET TRANSACTION READ ONLY"))
                c.execute(text("SET LOCAL statement_timeout='20s'"))
                try:
                    report["postgres"][name] = {
                        "rows": [dict(r) for r in c.execute(text(query)).mappings()],
                        "elapsed_ms": (time.perf_counter() - began) * 1000,
                    }
                except Exception as exc:
                    report["postgres"][name] = {
                        "error": type(exc).__name__,
                        "elapsed_ms": (time.perf_counter() - began) * 1000,
                    }
            save(output, report)
        for customer in load_state()["customers"]:
            with engine.begin() as c:
                c.execute(text("SET TRANSACTION READ ONLY"))
                c.execute(text("SET LOCAL statement_timeout='20s'"))
                row = (
                    c.execute(
                        text("""SELECT count(*) AS canonical_active,
            count(*) FILTER(WHERE c.incarnation=m.incarnation AND c.head_revision=m.source_head_revision) AS materialized,
            count(*) FILTER(WHERE c.incarnation=m.incarnation AND c.head_revision=m.source_head_revision
              AND v.incarnation=c.incarnation AND v.canonical_revision=c.head_revision
              AND v.projection_revision=m.projection_revision AND v.materialization_hash=m.content_hash
              AND coalesce(o.revision,0)=coalesce((m.document#>>'{catalog,catalog_offer_set_revision}')::bigint,0)) AS visible_current
            FROM platform.canonical_item c LEFT JOIN platform.item_materialization m USING(placement_bucket,tenant_id,item_id)
            JOIN platform.search_generation g ON g.tenant_id=c.tenant_id AND g.state='active'
            LEFT JOIN platform.visibility_progress v ON v.tenant_id=c.tenant_id AND v.placement_bucket=c.placement_bucket AND v.item_id=c.item_id AND v.generation_id=g.generation_id
            LEFT JOIN platform.catalog_offer_set o ON o.tenant_id=c.tenant_id AND o.item_id=c.item_id
            WHERE c.tenant_id=:tenant AND c.source_id=:source AND c.lifecycle='active'"""),
                        {"tenant": customer["tenant"], "source": customer["source"]},
                    )
                    .mappings()
                    .one()
                )
                report["coverage"].append({"tenant": customer["tenant"], **dict(row)})
            save(output, report)
    finally:
        engine.dispose()
    adapter = OpenSearch(Settings())
    try:
        for name, path in [
            ("health", "/_cluster/health"),
            ("tasks", "/_cluster/pending_tasks"),
            ("nodes", "/_nodes/stats/jvm,process,os,thread_pool,indices"),
        ]:
            began = time.perf_counter()
            response = adapter.request("GET", path)
            report["engine"][name] = {
                "status": response.status_code,
                "latency_ms": (time.perf_counter() - began) * 1000,
                "body": response.json(),
            }
            save(output, report)
    finally:
        adapter.close()
    report["complete"] = True
    save(output, report)
    print({"output": output, "coverage": report["coverage"]})


if __name__ == "__main__":
    main()
