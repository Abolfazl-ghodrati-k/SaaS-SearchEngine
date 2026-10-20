"""Reproducible CPU/validation and bounded-cache diagnostic; no external services."""

import json
import statistics

# Reuse deterministic pure contract fixtures; no live test fixture is invoked.
import sys
import time
import tracemalloc
from pathlib import Path

from qualification.kafka.phase1_analyze import distribution
from search_platform.configuration import lexical_registry_compilation_store as store

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from test_phase2_verified_content import rows  # noqa: E402


def main():
    registry, compilation = rows()
    samples = {"cold": [], "warm": []}
    cpu = {"cold": [], "warm": []}
    for number in range(400):
        modes = ("cold", "warm") if number % 2 == 0 else ("warm", "cold")
        for mode in modes:
            if mode == "cold":
                store._validated_artifact.cache_clear()
                store._registry_configuration_cached.cache_clear()
            else:
                store.verify_registry_row(compilation, registry)
                store._response(compilation)
            start, cpu_start = time.perf_counter(), time.thread_time()
            store.verify_registry_row(compilation, registry)
            store._response(compilation)
            cpu[mode].append((time.thread_time() - cpu_start) * 1000)
            samples[mode].append((time.perf_counter() - start) * 1000)
    store._validated_artifact.cache_clear()
    store._registry_configuration_cached.cache_clear()
    content = json.dumps(compilation["compiled_artifact"])
    registry_content = json.dumps(registry["normalized_configuration"])
    tracemalloc.start()
    for number in range(70):
        # Distinct valid JSON representations, all at the input-size ceiling.
        artifact_key = (
            " " * number + content + " " * (store.CACHE_CONTENT_BYTES - len(content) - number)
        )
        registry_key = (
            " " * number
            + registry_content
            + " " * (store.CACHE_CONTENT_BYTES - len(registry_content) - number)
        )
        store._validated_artifact(
            artifact_key, "1.1", "1.0", compilation["compiled_semantic_digest"]
        )
        store._registry_configuration(registry_key, registry["semantic_digest"])
    memory, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    result = {
        "scope": "pure single-field synthetic registry; existing pure compilation cache remains warm; 400 interleaved repetitions",
        "wall_ms": {mode: distribution(values) for mode, values in samples.items()},
        "cpu_ms": {mode: distribution(values) for mode, values in cpu.items()},
        "cpu_median_reduction_fraction": 1
        - statistics.median(cpu["warm"]) / statistics.median(cpu["cold"]),
        "cache_entries": {
            "artifact": store._validated_artifact.cache_info().currsize,
            "registry": store._registry_configuration_cached.cache_info().currsize,
        },
        "max_sized_key_tracemalloc_bytes": memory,
        "max_sized_key_peak_tracemalloc_bytes": peak,
        "key_bytes_per_cache_ceiling": 64 * store.CACHE_CONTENT_BYTES,
        "model_isolation": "_response deep copies cached artifact before returning",
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
