"""Diagnostic profiling of normal leased handlers; never writes canonical data."""

import argparse
import cProfile
import hashlib
import inspect
import io
import os
import pstats
import time
from pathlib import Path

from common import ROOT, load_state, save

from search_platform.configuration.settings import Settings
from search_platform.indexing.store import claim, process
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.infrastructure.performance import measuring


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="indexing-profile")
    parser.add_argument("--count", type=int, choices=range(1, 17), default=5)
    parser.add_argument("--no-profile", action="store_true")
    parser.add_argument("--kind", choices=("index", "visibility"), default="index")
    args = parser.parse_args()
    assert not (ROOT / f"{args.label}.json").exists()
    settings = Settings(database_url=os.environ["TEST_WORKER_URL"], database_pool_size=1)
    engine = build_engine(settings)
    adapter = OpenSearch(settings)
    tenant = load_state()["customers"][0]["tenant"]
    profile = cProfile.Profile()
    samples = []
    claim_handler, process_handler = claim, process
    if args.kind == "visibility":
        from search_platform.indexing.visibility import claim as claim_visibility
        from search_platform.indexing.visibility import process as process_visibility

        claim_handler, process_handler = claim_visibility, process_visibility
    source = Path(inspect.unwrap(process_handler).__globals__["__file__"])
    provenance = {
        "handler_source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "helper_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "kind": args.kind,
    }
    try:
        if not args.no_profile:
            profile.enable()
        for _ in range(args.count):
            start = time.perf_counter()
            with measuring(True) as claim_phases:
                work = claim_handler(
                    engine, tenant, "pilot-diagnostic", settings.worker_lease_seconds
                )
            claimed = time.perf_counter()
            if work is None:
                break
            with measuring(True) as process_phases:
                success = process_handler(engine, adapter, work)
            samples.append(
                {
                    "claim_seconds": claimed - start,
                    "process_seconds": time.perf_counter() - claimed,
                    "success": success,
                    "claim_phases": dict(claim_phases or {}),
                    "process_phases": dict(process_phases or {}),
                    "cprofile_enabled": not args.no_profile,
                    "provenance": provenance,
                    "scope": "normal leased handler with diagnostic timer overhead; not propagation throughput",
                }
            )
        profile.disable()
        output = io.StringIO()
        if args.no_profile:
            output.write(
                "cProfile disabled; retained timers and round-trip counts are diagnostic.\n"
            )
        else:
            pstats.Stats(profile, stream=output).sort_stats("cumulative").print_stats(40)
        (ROOT / f"{args.label}.txt").write_text(output.getvalue())
        save(f"{args.label}.json", samples)
        print(samples, flush=True)
    finally:
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
