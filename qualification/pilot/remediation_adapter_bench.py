import json
import statistics
import timeit

from pydantic import TypeAdapter

from search_platform.contracts.acceptance import ItemMutation

sample = {
    "schema_version": "1.0",
    "event_id": "benchmark",
    "source_id": "source",
    "entity": {"type": "item", "id": "benchmark"},
    "domain": "metadata",
    "operation": "create",
    "authority_generation": 1,
    "scope_epoch": 1,
    "ordering": {
        "mode": "platform_cas",
        "expected_head_revision": 0,
        "expected_domain_revision": 0,
    },
    "payload": {"title": "کالای آزمایشی"},
    "observed_at": "2026-10-09T00:00:00Z",
}
adapter = TypeAdapter(ItemMutation)
fresh = timeit.repeat(
    lambda: TypeAdapter(ItemMutation).validate_python(sample), repeat=5, number=100
)
reused = timeit.repeat(lambda: adapter.validate_python(sample), repeat=5, number=100)
print(
    json.dumps(
        {
            "records_per_repeat": 100,
            "fresh_adapter_seconds": fresh,
            "reused_adapter_seconds": reused,
            "median_speedup": statistics.median(fresh) / statistics.median(reused),
        }
    )
)
