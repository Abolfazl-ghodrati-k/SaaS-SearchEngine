"""Capture normal leased reconciliation failure classes without changing retry rules."""

import argparse
import hashlib
import inspect
import json
import sys
import time
from pathlib import Path

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.reconciliation import store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=24)
    args = parser.parse_args()
    if not 1 <= args.samples <= 100:
        parser.error("Use 1–100 normal leased samples")
    settings = Settings()
    engine, adapter = build_engine(settings), OpenSearch(settings)
    original_retry = store.retry
    failures = []

    def diagnostic_retry(engine, work, code, maximum=8):
        exception = sys.exception()
        frames = []
        traceback = exception.__traceback__ if exception else None
        while traceback:
            frames.append(
                {
                    "file": Path(traceback.tb_frame.f_code.co_filename).name,
                    "function": traceback.tb_frame.f_code.co_name,
                    "line": traceback.tb_lineno,
                }
            )
            traceback = traceback.tb_next
        cause = getattr(exception, "orig", None)
        failures.append(
            {
                "tenant": work["tenant_id"],
                "work_id": str(work["work_id"]),
                "item_id": work["item_id"],
                "attempt": work["attempts"],
                "retry_code": code,
                "exception_class": type(exception).__name__ if exception else None,
                "sqlstate": getattr(cause, "sqlstate", None),
                "constraint": getattr(getattr(cause, "diag", None), "constraint_name", None),
                "frames": frames,
            }
        )
        return original_retry(engine, work, code, maximum)

    store.retry = diagnostic_retry
    samples = []
    tenants = ["pilot-20261009-pilot-" + slug for slug in ("pars", "aria", "khaneh")]
    began = time.perf_counter()
    try:
        for ordinal in range(args.samples):
            tenant = tenants[ordinal % len(tenants)]
            started = time.perf_counter()
            work = store.claim(engine, tenant, "qualification-failure-observer", 300)
            claimed = time.perf_counter()
            result = None if work is None else store.evaluate(engine, adapter, work)
            samples.append(
                {
                    "tenant": tenant,
                    "ordinal": ordinal,
                    "claim_ms": (claimed - started) * 1000,
                    "process_ms": (time.perf_counter() - claimed) * 1000,
                    "claimed": work is not None,
                    "result": result,
                }
            )
        report = {
            "scope": "Normal durable claims/evaluation in capped reconciler; original retry/quarantine/lease fences preserved. Contended diagnostic, not isolated throughput or HTTP qualification.",
            "diagnostic_lease_seconds": 300,
            "samples": samples,
            "failures": failures,
            "seconds": time.perf_counter() - began,
            "source_sha256": hashlib.sha256(
                Path(inspect.getfile(store.evaluate)).read_bytes()
            ).hexdigest(),
            "helper_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        }
        print(json.dumps(report, default=str, indent=2))
    finally:
        store.retry = original_retry
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
