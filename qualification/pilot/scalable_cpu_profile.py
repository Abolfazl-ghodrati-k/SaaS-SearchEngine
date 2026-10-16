"""Overhead-bearing CPU profiles of exact initial and continuation work."""

import argparse
import cProfile
import hashlib
import io
import pstats
import time
from pathlib import Path

from common import ROOT, load_state, save, token
from scalability_queries import ALL_QUERY, canonical_oracle

from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.infrastructure.performance import measuring
from search_platform.search import scalable
from search_platform.search.exact_snapshot import decode, release
from search_platform.tenancy.authentication import verify_bearer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--count", type=int, required=True)
    args = parser.parse_args()
    output = f"scalable-cpu-{args.label}.json"
    assert not (ROOT / output).exists()
    settings = Settings(search_scalable_enabled=True)
    customer = load_state()["customers"][0]
    expected = canonical_oracle(customer)
    assert len(expected) == args.count
    engine, adapter = build_engine(settings), OpenSearch(settings)
    claims = verify_bearer("Bearer " + token(customer), settings)
    request = ProfileSearchRequest(
        q=ALL_QUERY,
        size=50,
        facets=["source", "category"],
        sort={"field": "identifier", "direction": "asc"},
    )
    report = {
        "scope": "Direct synchronous search function, cProfile overhead; excludes HTTP and is not performance qualification",
        "source_sha256": {
            name: hashlib.sha256(Path(scalable.__file__).with_name(name).read_bytes()).hexdigest()
            for name in ("scalable.py", "exact_snapshot.py", "profile.py")
        },
        "tenant": customer["tenant"],
        "expected": args.count,
        "phases": [],
        "completed": False,
    }
    cursor = None
    try:
        for phase, offset in (("initial", 0), ("continuation", 50)):
            profiler = cProfile.Profile()
            began = time.perf_counter()
            with measuring(True) as counters:
                profiler.enable()
                try:
                    response = scalable.run(engine, adapter, settings, claims, request)
                finally:
                    profiler.disable()
                    stream = io.StringIO()
                    pstats.Stats(profiler, stream=stream).sort_stats("cumulative").print_stats(60)
                    (ROOT / f"scalable-cpu-{args.label}-{phase}.txt").write_text(stream.getvalue())
            cursor = cursor or response.next_cursor
            assert response.item_total == len(expected)
            assert [r.item_id for r in response.items] == [
                r["item_id"] for r in expected[offset : offset + 50]
            ]
            report["phases"].append(
                {
                    "phase": phase,
                    "instrumented_seconds": time.perf_counter() - began,
                    "counters": counters,
                }
            )
            save(output, report)
            request = request.model_copy(update={"cursor": response.next_cursor})
        report["completed"] = True
        save(output, report)
        print(report, flush=True)
    finally:
        if cursor:
            release(engine, claims, decode(cursor, settings)[0])
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
