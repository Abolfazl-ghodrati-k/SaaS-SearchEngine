"""Small read-only PostgreSQL transaction/lock samples during paired loads."""

import argparse
import json
import time
from datetime import datetime, timezone

from common import ROOT, admin_engine
from sqlalchemy import text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--seconds", type=int, default=100)
    args = parser.parse_args()
    assert args.seconds > 0 and args.label.replace("-", "").isalnum()
    path = ROOT / ("focused-pressure-" + args.label + ".jsonl")
    assert not path.exists()
    engine = admin_engine()
    began = time.perf_counter()
    try:
        with path.open("w") as output:
            while time.perf_counter() - began < args.seconds:
                sample = {"at": datetime.now(timezone.utc).isoformat()}
                with engine.begin() as c:
                    c.execute(text("SET TRANSACTION READ ONLY"))
                    c.execute(text("SET LOCAL statement_timeout='2s'"))
                    sample["activity"] = [
                        dict(r)
                        for r in c.execute(
                            text("""SELECT application_name,state,wait_event_type,wait_event,count(*) AS sessions,
                      max(extract(epoch FROM clock_timestamp()-xact_start)) AS oldest_transaction_seconds,
                      max(extract(epoch FROM clock_timestamp()-query_start)) AS oldest_query_seconds,
                      count(*) FILTER(WHERE cardinality(pg_blocking_pids(pid))>0) AS blocked_sessions
                      FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()
                      GROUP BY 1,2,3,4""")
                        ).mappings()
                    ]
                    sample["locks"] = [
                        dict(r)
                        for r in c.execute(
                            text(
                                "SELECT mode,granted,count(*) AS count FROM pg_locks GROUP BY mode,granted"
                            )
                        ).mappings()
                    ]
                output.write(json.dumps(sample, default=str) + "\n")
                output.flush()
                time.sleep(2)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
