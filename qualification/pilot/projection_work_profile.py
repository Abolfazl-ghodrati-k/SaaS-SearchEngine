"""Measure normal durable projection/fanout handlers inside their capped worker."""

import hashlib
import inspect
import json
import time
from pathlib import Path

from sqlalchemy import event

from search_platform.catalog.worker import claim as fanout_claim
from search_platform.catalog.worker import process as fanout_process
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.projection.store import claim_work
from search_platform.projection.worker import process_claim

settings = Settings()
engine = build_engine(settings)
queries = []


@event.listens_for(engine, "before_cursor_execute")
def before(c, cursor, statement, parameters, context, many):
    context.diagnostic_start = time.perf_counter()


@event.listens_for(engine, "after_cursor_execute")
def after(c, cursor, statement, parameters, context, many):
    queries.append((statement, (time.perf_counter() - context.diagnostic_start) * 1000))


samples = []
try:
    for kind in ("fanout", "projection"):
        for ordinal in range(8):
            queries.clear()
            began = time.perf_counter()
            if kind == "fanout":
                work = fanout_claim(engine, "pilot-20261009-pilot-pars", 300)
                claimed = time.perf_counter()
                result = None if work is None else fanout_process(engine, work)
            else:
                work = claim_work(engine, "pilot-20261009-pilot-pars", "qualification-timer", 300)
                claimed = time.perf_counter()
                result = None if work is None else process_claim(engine, work, settings)
            samples.append(
                {
                    "kind": kind,
                    "ordinal": ordinal,
                    "claim_ms": (claimed - began) * 1000,
                    "process_ms": (time.perf_counter() - claimed) * 1000,
                    "success": result,
                    "sql_calls": len(queries),
                    "sql_wall_ms": sum(ms for sql, ms in queries),
                    "slowest_sql": [
                        {"statement": sql, "ms": ms}
                        for sql, ms in sorted(queries, key=lambda q: q[1], reverse=True)[:3]
                    ],
                    "first_sample_includes_import_and_pool_overhead": ordinal == 0,
                }
            )
    report = {
        "scope": "Normal durably leased handlers, timer overhead, same worker CPU/memory cap, contended S3 preparation; not isolated throughput or HTTP qualification",
        "diagnostic_lease_seconds": 300,
        "samples": samples,
        "source_sha256": {
            name: hashlib.sha256(
                Path(inspect.getfile(inspect.unwrap(function))).read_bytes()
            ).hexdigest()
            for name, function in [("fanout", fanout_process), ("projection", process_claim)]
        },
    }
    print(json.dumps(report, default=str, indent=2))
finally:
    engine.dispose()
