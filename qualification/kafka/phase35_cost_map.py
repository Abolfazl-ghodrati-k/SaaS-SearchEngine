"""Partition actual correlated operations; overlapping envelopes are never added."""

import json
from collections import defaultdict

from qualification.kafka.phase1_analyze import distribution, parse_logs
from qualification.kafka.phase35_analyze import EVIDENCE


def partition(trace):
    spans = []
    facets = [e for e in trace["events"] if e["name"] == "_facets"]
    for event in trace["events"]:
        name = event["name"]
        if name == "opensearch":
            category = (
                "facets_adapter"
                if any(f["start_ms"] <= event["start_ms"] < f["start_ms"] + f["ms"] for f in facets)
                else "other_engine_adapter"
            )
        elif name in ("sql", "dbapi_commit", "pool_queue_get"):
            category = name
        else:
            continue
        spans.append((event["start_ms"], event["start_ms"] + event["ms"], category))
    edges = sorted({0, trace["ms"], *(x for start, end, _ in spans for x in (start, end))})
    values = defaultdict(float)
    for start, end in zip(edges, edges[1:]):
        covering = [category for left, right, category in spans if left <= start and end <= right]
        assert len(covering) <= 1, (trace["request_id"], covering)
        values[covering[0] if covering else "server_residual"] += end - start
    assert abs(sum(values.values()) - trace["ms"]) < 0.01
    return dict(values)


def main():
    result = {}
    for path in sorted(EVIDENCE.iterdir()):
        if not (path / "load.json").exists():
            continue
        traces = {t["request_id"]: t for t in parse_logs(path / "api.log.gz")["trace"]}
        if not traces:
            continue
        operations = []
        for sample in json.loads((path / "load.json").read_text())["samples"]:
            if sample["case"] != "pagination":
                continue
            value = defaultdict(float)
            for http in sample["http"]:
                trace = traces[http["request_id"]]
                assert trace["dropped_events"] == 0
                for key, ms in partition(trace).items():
                    value[key] += ms
            value["client_transport_assertion_residual"] = sample["operation_ms"] - sum(
                value.values()
            )
            operations.append(
                {
                    "operation_ms": sample["operation_ms"],
                    "partition_ms": dict(value),
                    "requests": [h["request_id"] for h in sample["http"]],
                }
            )
        keys = set().union(*(o["partition_ms"] for o in operations))
        result[path.name] = {
            "count": len(operations),
            "ranked_mean_contributions_ms": sorted(
                (
                    (k, sum(o["partition_ms"].get(k, 0) for o in operations) / len(operations))
                    for k in keys
                ),
                key=lambda pair: -pair[1],
            ),
            "distributions": {
                k: distribution([o["partition_ms"].get(k, 0) for o in operations]) for k in keys
            },
            "slowest_operations": sorted(operations, key=lambda o: -o["operation_ms"])[:10],
            "note": "Exclusive SQL/commit/pure-queue/adapter intervals. Server residual includes pre-ping, Python, dispatch and scheduling; client residual includes transport/assertion/scheduling. Means partition operations; independent percentiles are not additive.",
        }
    (EVIDENCE / "exclusive-pagination-cost-map.json").write_text(
        json.dumps(result, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
