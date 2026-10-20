"""Compare cache-copy allocation only; public facet models are prepared first."""

import ast
import json
import statistics
import time
import tracemalloc
from pathlib import Path

from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import FacetBucket, FacetMetadata
from search_platform.search import indexed

settings = Settings(database_url="postgresql+psycopg://unused", auth_signing_key="x" * 32)
source = Path("qualification/kafka/.runtime/phase35/preliminary-indexed.py").read_text()
function = next(
    n
    for n in ast.parse(source).body
    if isinstance(n, ast.FunctionDef) and n.name == "_facet_snapshot"
)
namespace = dict(vars(indexed))
exec(
    compile(ast.Module(body=[function], type_ignores=[]), "preliminary_encoder", "exec"), namespace
)
results = {}
for label, count, length in [("target-sized", 5, 12), ("oversize-public-response", 1000, 1024)]:
    facets = {
        f"facet{n}": [FacetBucket(value="x" * length, count=i) for i in range(count)]
        for n in range(4)
    }
    metadata = {name: FacetMetadata(scope="indexed_pit_matches", complete=True) for name in facets}
    result = {}
    for name, fn in [
        ("preliminary", namespace["_facet_snapshot"]),
        ("bounded", indexed._facet_snapshot),
    ]:
        cpu, peaks = [], []
        for _ in range(5):
            tracemalloc.start()
            started = time.thread_time_ns()
            saved = fn(facets, metadata, settings)
            cpu.append((time.thread_time_ns() - started) / 1e6)
            peaks.append(tracemalloc.get_traced_memory()[1])
            tracemalloc.stop()
        result[name] = {
            "median_cpu_ms_with_tracemalloc": statistics.median(cpu),
            "peak_additional_traced_bytes": max(peaks),
            "snapshot_stored": saved is not None,
        }
    results[label] = result
print(
    json.dumps(
        {
            "note": "Prepared public facet models excluded; tracemalloc perturbs CPU. Oversize case must return None in both variants; bounded version rejects before copying/encoding.",
            "results": results,
        },
        indent=2,
    )
)
