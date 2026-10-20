"""Read-only, bounded database and engine observer for Phase 1."""

import json
import os
import time

import httpx
from sqlalchemy import create_engine, text


def main():
    engine = create_engine(os.environ["TEST_ADMIN_URL"], pool_size=1, max_overflow=0)
    adapter = httpx.Client(
        base_url=os.environ["OPENSEARCH_URL"],
        auth=("admin", os.environ["OPENSEARCH_PASSWORD"]),
        verify=False,
        trust_env=False,
        timeout=5,
    )
    end = time.perf_counter() + int(os.environ.get("OBS_SECONDS", "100"))
    count = 0
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            print(json.dumps({"observer_ready": True}), flush=True)
            while time.perf_counter() < end:
                rows = (
                    connection.execute(
                        text("""SELECT pid,state,wait_event_type,wait_event,
                    pg_blocking_pids(pid) AS blockers,
                    extract(epoch FROM clock_timestamp()-xact_start)::float8 AS xact_seconds,
                    split_part(ltrim(query),' ',1) AS command
                    FROM pg_stat_activity WHERE datname=current_database()
                    AND usename='search_app'""")
                    )
                    .mappings()
                    .all()
                )
                result = {"utc_ns": time.time_ns(), "states": [dict(row) for row in rows]}
                if count % 20 == 0:
                    payload = adapter.request(
                        "GET", "/_nodes/stats/jvm,process,thread_pool,indices"
                    ).json()
                    result["nodes"] = [
                        {
                            "jvm": n["jvm"],
                            "process": n["process"],
                            "search_pool": n["thread_pool"]["search"],
                            "search": n["indices"]["search"],
                        }
                        for n in payload.get("nodes", {}).values()
                    ]
                print(json.dumps(result), flush=True)
                count += 1
                time.sleep(0.25)
    finally:
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
