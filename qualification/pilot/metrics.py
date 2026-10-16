"""Read-only PostgreSQL/OpenSearch/process evidence; unavailable is explicit."""

import json
import os
import time
from datetime import datetime, timezone

import httpx
from common import ROOT, admin_engine, save
from sqlalchemy import text


def snapshot():
    result = {"at": datetime.now(timezone.utc).isoformat()}
    engine = admin_engine()
    try:
        with engine.connect() as connection:
            result["postgres"] = dict(
                connection.execute(
                    text(
                        "SELECT numbackends,xact_commit,xact_rollback,deadlocks,blks_read,blks_hit,temp_bytes,pg_database_size(datid) AS bytes FROM pg_stat_database WHERE datname=current_database()"
                    )
                )
                .mappings()
                .one()
            )
            result["connections"] = [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT usename,state,wait_event_type,wait_event,count(*) AS count FROM pg_stat_activity WHERE datname=current_database() GROUP BY usename,state,wait_event_type,wait_event"
                    )
                ).mappings()
            ]
            result["locks"] = [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT mode,granted,count(*) AS count FROM pg_locks GROUP BY mode,granted"
                    )
                ).mappings()
            ]
            result["work"] = {}
            for table in (
                "outbox",
                "index_work",
                "visibility_work",
                "generation_rebuild",
                "generation_catchup",
                "generation_validation",
                "plan_generation_activation",
                "generation_rollback",
                "catalog_fanout",
                "reconciliation_work",
            ):
                columns = (
                    connection.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns WHERE table_schema='platform' AND table_name=:name"
                        ),
                        {"name": table},
                    )
                    .scalars()
                    .all()
                )
                column = (
                    "state" if "state" in columns else "status" if "status" in columns else None
                )
                if column:
                    result["work"][table] = [
                        dict(row)
                        for row in connection.execute(
                            text(
                                f"SELECT {column},count(*) AS count FROM platform.{table} GROUP BY {column}"
                            )
                        ).mappings()
                    ]
                else:
                    result["work"][table] = "unavailable: table/status column absent"
            result["search_leases"] = connection.execute(
                text("SELECT count(*) FROM platform.search_request_lease")
            ).scalar_one()
            result["index_completions_per_minute"] = [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT tenant_id,generation_id,actor,date_trunc('minute',happened_at) AS minute,count(*) AS count FROM platform.index_transition WHERE state='completed' GROUP BY tenant_id,generation_id,actor,date_trunc('minute',happened_at) ORDER BY minute"
                    )
                ).mappings()
            ]
            result["projection_completions_per_minute"] = [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT date_trunc('minute',happened_at) AS minute,count(*) AS count "
                        "FROM platform.projection_transition WHERE state='completed' "
                        "GROUP BY minute ORDER BY minute"
                    )
                ).mappings()
            ]
            result["oldest_pending_projection"] = connection.execute(
                text(
                    "SELECT extract(epoch FROM clock_timestamp()-min(created_at)) "
                    "FROM platform.outbox WHERE state IN ('pending','retry_wait','processing')"
                )
            ).scalar_one()
    except Exception as exc:
        result["postgres_error"] = type(exc).__name__
    finally:
        engine.dispose()
    try:
        with httpx.Client(
            verify=False,
            timeout=5,
            trust_env=False,
            auth=("admin", os.environ["OPENSEARCH_PASSWORD"]),
        ) as client:
            base = os.environ["OPENSEARCH_URL"]
            for label, path in [
                ("cluster", "/_cluster/health"),
                (
                    "nodes",
                    "/_nodes/stats/jvm,process,os,thread_pool,indices,breaker,fs?filter_path=nodes.*.jvm.mem,nodes.*.jvm.gc,nodes.*.process.cpu,nodes.*.os.swap,nodes.*.thread_pool.search,nodes.*.thread_pool.write,nodes.*.breakers,nodes.*.indices.indexing,nodes.*.indices.search,nodes.*.indices.segments,nodes.*.fs.total",
                ),
            ]:
                response = client.get(base + path)
                response.raise_for_status()
                result[label] = response.json()
    except Exception as exc:
        result["opensearch_error"] = type(exc).__name__
    return result


def record(stop, name):
    with (ROOT / (name + "-metrics.jsonl")).open("w") as output:
        while not stop.is_set():
            output.write(json.dumps(snapshot(), default=str) + "\n")
            output.flush()
            stop.wait(5)


if __name__ == "__main__":
    save("metrics-" + str(int(time.time())) + ".json", snapshot())
