"""Bounded CPU cost of response-only durable facet metadata (no network claim)."""

import json
import statistics
import time

from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import (
    FacetBucket,
    FacetMetadata,
    ProfileSearchRequest,
)
from search_platform.search.indexed import _facet_snapshot, _restore_facets

settings = Settings(database_url="postgresql+psycopg://unused", auth_signing_key="x" * 32)
results = {}
for buckets in (0, 10, 100, 1000):
    facets = {"identifier": [FacetBucket(value=str(i), count=i) for i in range(buckets)]}
    metadata = {"identifier": FacetMetadata(scope="indexed_pit_matches", complete=True)}
    request = ProfileSearchRequest(q="shared", facets=["identifier"])
    samples = {"encode_cpu_ms": [], "restore_cpu_ms": []}
    saved = None
    for _ in range(200):
        start = time.thread_time_ns()
        saved = _facet_snapshot(facets, metadata, settings)
        samples["encode_cpu_ms"].append((time.thread_time_ns() - start) / 1e6)
        if saved is not None:
            start = time.thread_time_ns()
            assert _restore_facets(saved, request, settings) == (facets, metadata)
            samples["restore_cpu_ms"].append((time.thread_time_ns() - start) / 1e6)
    results[buckets] = {
        "persisted": saved is not None,
        **{k: statistics.median(v) if v else None for k, v in samples.items()},
    }
print(json.dumps(results, indent=2))
