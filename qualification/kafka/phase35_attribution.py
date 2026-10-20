"""Bounded pagination decomposition; never sums overlapping percentile spans."""

import json
from collections import defaultdict

from qualification.kafka.phase1_analyze import distribution, parse_logs, stages
from qualification.kafka.phase35_analyze import EVIDENCE


def main():
    results = {}
    for path in sorted(EVIDENCE.iterdir()):
        if (
            not path.is_dir()
            or not (path / "load.json").exists()
            or not (path / "api.log.gz").exists()
        ):
            continue
        data = parse_logs(path / "api.log.gz")
        if not data["trace"]:
            continue
        load = json.loads((path / "load.json").read_text())
        lookup = {h["request_id"]: (s["case"], h) for s in load["samples"] for h in s["http"]}
        groups = defaultdict(lambda: defaultdict(list))
        for trace in data["trace"]:
            match = lookup.get(trace["request_id"])
            if match is None or match[0] != "pagination":
                continue
            http = match[1]
            kind = (
                "release"
                if http["kind"] == "release"
                else "continuation"
                if http["page"]
                else "first"
            )
            target = groups[kind]
            for name, value in stages(trace).items():
                target[name].append(value)
            transactions = sorted(
                (e for e in trace["events"] if e["name"] == "transaction_body_until_commit"),
                key=lambda e: e["start_ms"],
            )
            for i, transaction in enumerate(transactions):
                label = (
                    "release_control"
                    if kind == "release"
                    else "initial_control"
                    if i == 0
                    else "final_control"
                )
                target[label + "_body"].append(transaction["ms"])
                end = transaction["start_ms"] + transaction["ms"]
                commit = next(
                    (
                        e
                        for e in trace["events"]
                        if e["name"] == "dbapi_commit" and e["start_ms"] >= end - 0.01
                    ),
                    None,
                )
                if commit:
                    target[label + "_through_commit"].append(
                        commit["start_ms"] + commit["ms"] - transaction["start_ms"]
                    )
            for event in trace["events"]:
                if event["name"] == "opensearch":
                    label = (
                        "engine_search"
                        if event["kind"] == "search"
                        else "pit_close"
                        if event["method"] == "DELETE"
                        else "pit_create"
                    )
                    target[label].append(event["ms"])
                if (
                    event["name"] == "sql"
                    and "persist_indexed_cursor" in event["statement"].lower()
                ):
                    target["cursor_persist_call"].append(event["ms"])
        results[path.name] = {
            kind: {k: distribution(values) for k, values in target.items()}
            for kind, target in groups.items()
        }
    (EVIDENCE / "pagination-attribution.json").write_text(json.dumps(results, indent=2) + "\n")
    print(
        json.dumps(
            {
                label: {
                    kind: {
                        k: v
                        for k, v in values.items()
                        if k
                        in (
                            "http",
                            "initial_control_through_commit",
                            "final_control_through_commit",
                            "cursor_persist_call",
                            "pool_queue_get",
                            "_facets",
                            "pit_create",
                            "pit_close",
                            "engine_search",
                            "thread_dispatch",
                        )
                    }
                    for kind, values in run.items()
                }
                for label, run in results.items()
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
