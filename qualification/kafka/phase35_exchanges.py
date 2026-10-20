"""Report actual per-HTTP adapter and aggregation executions from detailed traces."""

import json
from collections import Counter, defaultdict

from qualification.kafka.phase1_analyze import distribution, parse_logs
from qualification.kafka.phase35_analyze import EVIDENCE


def main():
    output = {}
    candidate = (
        "final-candidate-detail"
        if (EVIDENCE / "final-candidate-detail/load.json").exists()
        else "candidate-detail"
    )
    for label in ("baseline-detail-r2", candidate):
        path = EVIDENCE / label
        traces = {t["request_id"]: t for t in parse_logs(path / "api.log.gz")["trace"]}
        groups = defaultdict(lambda: defaultdict(list))
        operations = []
        for sample in json.loads((path / "load.json").read_text())["samples"]:
            if sample["case"] != "pagination":
                continue
            total = 0
            for http in sample["http"]:
                trace = traces[http["request_id"]]
                kind = (
                    "release"
                    if http["kind"] == "release"
                    else "continuation"
                    if http["page"]
                    else "first"
                )
                engine = [e for e in trace["events"] if e["name"] == "opensearch"]
                facets = [e for e in trace["events"] if e["name"] == "_facets"]
                aggregation = [
                    e
                    for e in engine
                    if any(f["start_ms"] <= e["start_ms"] < f["start_ms"] + f["ms"] for f in facets)
                ]
                total += len(engine)
                metrics = groups[kind]
                metrics["requests"].append(len(engine))
                metrics["facet_aggregation_requests"].append(len(aggregation))
                metrics["adapter_ms"].append(sum(e["ms"] for e in engine))
                metrics["engine_took_ms"].append(sum(e.get("engine_took_ms", 0) for e in engine))
                metrics["facet_adapter_ms"].append(sum(e["ms"] for e in aggregation))
                metrics["facet_took_ms"].append(
                    sum(e.get("engine_took_ms", 0) for e in aggregation)
                )
            operations.append(total)
        output[label] = {
            "complete_operation_request_counts": dict(Counter(operations)),
            "per_http": {
                kind: {metric: distribution(values) for metric, values in metrics.items()}
                for kind, metrics in groups.items()
            },
            "note": "Adapter intervals include client/transport/response work; took is engine-reported search execution. Differences are not pure network latency. Detailed windows are not matched throughput controls.",
        }
    aggregate_runs = {}
    for path in sorted(EVIDENCE.iterdir()):
        if not (path / "load.json").exists():
            continue
        data = parse_logs(path / "api.log.gz")
        phases = {p["request_id"]: p for p in data["phases"]}
        if not phases:
            continue
        by_case = defaultdict(list)
        for sample in json.loads((path / "load.json").read_text())["samples"]:
            assert all(h["request_id"] in phases for h in sample["http"])
            count = sum(phases[h["request_id"]].get("opensearch_count", 0) for h in sample["http"])
            by_case[sample["case"]].append(count)
        aggregate_runs[path.name] = {
            case: dict(Counter(values)) for case, values in by_case.items()
        }
    output["aggregate_call_counts_by_run_and_query"] = aggregate_runs
    (EVIDENCE / "opensearch-exchanges.json").write_text(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    main()
