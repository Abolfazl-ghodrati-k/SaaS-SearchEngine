"""Isolated logged scratch-counter commits; never changes canonical records."""

import json
import os
import time
from datetime import datetime, timezone
from statistics import median

from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine


def percentile(values, p):
    return sorted(values)[min(len(values) - 1, int((len(values) - 1) * p + 0.999999))]


def main():
    mode = os.environ.get("COMMIT_DRIVER", "default")
    if mode not in ("default", "deadline"):
        raise ValueError("Unknown commit driver")
    engine = (
        build_engine(Settings(database_url=os.environ["TEST_ADMIN_URL"], database_pool_size=1))
        if mode == "deadline"
        else create_engine(
            os.environ["TEST_ADMIN_URL"], pool_size=1, max_overflow=0, pool_pre_ping=True
        )
    )
    created = False
    samples = []
    try:
        with engine.begin() as c:
            c.execute(
                text(
                    "CREATE TABLE platform.qualification_commit_probe_oct18 (singleton boolean PRIMARY KEY,value integer NOT NULL)"
                )
            )
            created = True
            c.execute(text("INSERT INTO platform.qualification_commit_probe_oct18 VALUES(true,0)"))
        for i in range(200):
            with engine.connect() as c:
                tx = c.begin()
                start = time.perf_counter()
                c.execute(
                    text(
                        "UPDATE platform.qualification_commit_probe_oct18 SET value=value+1 WHERE singleton"
                    )
                )
                queried = time.perf_counter()
                tx.commit()
                ended = time.perf_counter()
                samples.append(
                    {
                        "sequence": i,
                        "sql_ms": (queried - start) * 1000,
                        "commit_ms": (ended - queried) * 1000,
                    }
                )
        print(
            json.dumps(
                {
                    "utc": datetime.now(timezone.utc).isoformat(),
                    "scope": "Scratch logged counter only; synchronous_commit unchanged",
                    "driver": mode,
                    "commit_p50_ms": median(s["commit_ms"] for s in samples),
                    "commit_p95_ms": percentile([s["commit_ms"] for s in samples], 0.95),
                    "commit_p99_ms": percentile([s["commit_ms"] for s in samples], 0.99),
                    "samples": samples,
                }
            ),
            flush=True,
        )
    finally:
        if created:
            with engine.begin() as c:
                c.execute(text("DROP TABLE platform.qualification_commit_probe_oct18"))
        engine.dispose()


if __name__ == "__main__":
    main()
