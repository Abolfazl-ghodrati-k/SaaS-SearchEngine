"""Aggregate retained measurements without changing acceptance or raw evidence."""

import argparse
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path


def read_lines(path):
    for line in path.read_text().splitlines():
        if line:
            yield json.loads(line)


def memory_bytes(value):
    match = re.fullmatch(r"([\d.]+)([KMGT]?i?B)", value.strip())
    if not match:
        return None
    number, unit = match.groups()
    exponent = {"B": 0, "KB": 1, "KiB": 1, "MB": 2, "MiB": 2, "GB": 3, "GiB": 3, "TB": 4, "TiB": 4}[
        unit
    ]
    return float(number) * (1024 if "i" in unit else 1000) ** exponent


def aggregate(root, campaign):
    state = json.loads((root / "state.json").read_text())
    result = {"run_id": state["run_id"], "customers": [], "stages": [], "resources": {}}
    for customer in state["customers"]:
        generations = []
        for registry, generation in customer["generations"].items():
            stages = generation["stages"]
            start = stages["compiled-index"]["requested_at"]
            end = stages["activation"]["activated_at"]
            generations.append(
                {
                    "registry_revision": int(registry),
                    "generation_id": generation["construction"]["generation_id"],
                    "weights": generation["weights"],
                    "lifecycle": {name: operation["status"] for name, operation in stages.items()},
                    "requested_at": start,
                    "activated_at": end,
                    "compiled_request_to_activation_seconds": (
                        datetime.fromisoformat(end.replace("Z", "+00:00"))
                        - datetime.fromisoformat(start.replace("Z", "+00:00"))
                    ).total_seconds(),
                    "harness_seconds": generation.get("seconds"),
                    "ranking": [item["item_id"] for item in generation["ranking"]["items"]],
                    "compiled_semantic_digest": generation["ranking"]["compiled_semantic_digest"],
                }
            )
        result["customers"].append(
            {
                "tenant": customer["tenant"],
                "source": customer["source"],
                "principal": customer["principal"],
                "serving_registry_revision": customer.get("serving_version", 2),
                "ingestion": {
                    key: value for key, value in customer["ingestion"].items() if key != "receipts"
                },
                "authentication_negative_cases": [
                    case["case"] for case in customer["authentication"]["negative_cases"]
                ],
                "generations": generations,
            }
        )
    for path in sorted(root.glob("*-summary.json")):
        if path.name == "qualification-summary.json":
            continue
        result["stages"].append(json.loads(path.read_text()))
    campaign_file = root / "final-campaign.json"
    final = (
        [
            json.loads((root / name).read_text())
            for name in json.loads(campaign_file.read_text())["profiles"]
        ]
        if campaign_file.exists()
        else [stage for stage in result["stages"] if stage["stage"].endswith(campaign)]
    )
    result["selected_profiles"] = final
    result["final_campaign"] = {
        "completed_profiles": len(final),
        "required_profiles": 13,
        "passed_profiles": sum(stage["passed"] for stage in final),
        "performance_passed": len(final) == 13 and all(stage["passed"] for stage in final),
        "semantic_violations": sum(stage["correctness_violations"] for stage in final),
        "requests": sum(stage["requests"] for stage in final),
        "confirmed_foreign_denials": sum(
            stage["denied_foreign_requests"]["confirmed_denials"] for stage in final
        ),
    }
    for path in root.glob("*-docker.jsonl"):
        for record in read_lines(path):
            for stat in record.get("stats", []):
                name = stat["Name"]
                if "pilot-driver-run" in name:
                    name = "pilot-driver"
                peak = result["resources"].setdefault(
                    name, {"max_cpu_percent": 0, "max_memory_bytes": 0}
                )
                peak["max_cpu_percent"] = max(
                    peak["max_cpu_percent"], float(stat["CPUPerc"].rstrip("%"))
                )
                peak["max_memory_bytes"] = max(
                    peak["max_memory_bytes"], memory_bytes(stat["MemUsage"].split("/")[0]) or 0
                )
    result["oom_observed"] = False
    result["max_restart_count"] = 0
    for path in root.glob("*-docker.jsonl"):
        for record in read_lines(path):
            for container in record.get("containers", []):
                result["oom_observed"] |= bool(container["state"].get("OOMKilled"))
                result["max_restart_count"] = max(
                    result["max_restart_count"], container["restart_count"]
                )
            for counters in record.get("cgroups", {}).values():
                if isinstance(counters, dict):
                    result["oom_observed"] |= counters.get("oom_kill", 0) > 0
    labels = [stage["stage"] for stage in final]
    metrics = sorted(
        [record for label in labels for record in read_lines(root / (label + "-metrics.jsonl"))],
        key=lambda record: record["at"],
    )
    postgres = [record["postgres"] for record in metrics if "postgres" in record]
    result["database"] = {
        "max_connections": max((value["numbackends"] for value in postgres), default=None),
        "max_deadlocks_cumulative": max((value["deadlocks"] for value in postgres), default=None),
        "max_temp_bytes_cumulative": max((value["temp_bytes"] for value in postgres), default=None),
        "max_database_bytes": max((value["bytes"] for value in postgres), default=None),
        "pool_checkout_wait": "unavailable: not instrumented separately",
        "disk_iops_latency_utilization": "unavailable: no host disk profiler",
    }
    nodes = [
        node for record in metrics for node in record.get("nodes", {}).get("nodes", {}).values()
    ]
    result["opensearch"] = {
        "cluster_states": sorted(
            {record["cluster"]["status"] for record in metrics if "cluster" in record}
        ),
        "max_heap_used_percent": max(
            (node["jvm"]["mem"]["heap_used_percent"] for node in nodes), default=None
        ),
        "max_search_queue": max(
            (node["thread_pool"]["search"]["queue"] for node in nodes), default=None
        ),
        "max_search_rejections_cumulative": max(
            (node["thread_pool"]["search"]["rejected"] for node in nodes), default=None
        ),
        "max_swap_used_bytes": max(
            (node["os"]["swap"]["used_in_bytes"] for node in nodes), default=None
        ),
        "last_jvm_gc": nodes[-1]["jvm"]["gc"] if nodes else None,
        "last_fs_total": nodes[-1]["fs"]["total"] if nodes else None,
    }
    result["phase_completion"] = {
        key: bool(state.get(key))
        for key in (
            "journey_complete",
            "correctness_complete",
            "concurrent_transition_complete",
            "offer_freshness_verified",
        )
    }
    result["recovery_files"] = sorted(path.name for path in root.glob("recovery-*.json"))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--manifest", action="store_true")
    parser.add_argument("--campaign", default="qualified-v3")
    args = parser.parse_args()
    result = aggregate(args.root, args.campaign)
    (args.root / "qualification-summary.json").write_text(json.dumps(result, indent=2))
    if args.manifest:
        manifest = {
            str(path.relative_to(args.root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(args.root.rglob("*"))
            if path.is_file() and path.name != "sha256-manifest.json"
        }
        (args.root / "sha256-manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps(result["final_campaign"]))


if __name__ == "__main__":
    main()
