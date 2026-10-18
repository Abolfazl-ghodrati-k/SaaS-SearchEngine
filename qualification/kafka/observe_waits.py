"""Payload-free PostgreSQL wait sampling during the instrumented diagnostic."""

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, text


def main():
    engine = create_engine(os.environ["TEST_ADMIN_URL"], pool_size=1, max_overflow=0)
    status = Path(
        os.environ.get(
            "OBS_STATUS",
            "/workspace/docs/architecture/kafka-search-migration/evidence/T14/s1-phases2/result.json",
        )
    )
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            print(json.dumps({"observer_ready": True}), flush=True)
            duration = int(os.environ.get("OBS_SECONDS", "120"))
            assert 1 <= duration <= 1800
            deadline = time.monotonic() + duration
            while time.monotonic() < deadline:
                report = json.loads(status.read_text()) if status.exists() else {}
                if report.get("finished_utc"):
                    break
                rows = (
                    c.execute(
                        text("""SELECT pid,state,wait_event_type,wait_event,
                    pg_blocking_pids(pid) AS blocking_pids,
                    split_part(ltrim(query),' ',1) AS command,
                    extract(epoch FROM clock_timestamp()-xact_start)::float8 AS transaction_age
                    FROM pg_stat_activity WHERE datname=current_database() AND usename='search_app'""")
                    )
                    .mappings()
                    .all()
                )
                print(
                    json.dumps(
                        {
                            "utc": datetime.now(timezone.utc).isoformat(),
                            "states": [dict(r) for r in rows],
                        }
                    ),
                    flush=True,
                )
                time.sleep(0.1)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
