"""Sequential frozen local API replica campaigns with exclusive dependencies."""

import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/p1/task18-evidence"
COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    ".env.example",
    "-f",
    "compose.yaml",
    "-f",
    "qualification/task18/compose.yaml",
    "--profile",
    "qualification",
]


def ready(replicas):
    deadline = time.monotonic() + 300
    successes = 0
    while successes < max(50, replicas * 8):
        if time.monotonic() > deadline:
            raise TimeoutError("Local API readiness")
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:18018/search?operation=lexical&i={successes}", timeout=5
            ) as response:
                assert response.status == 200
                value = json.load(response)
                assert value["item_total"] == 1
            successes += 1
        except Exception:
            successes = 0
            time.sleep(1)
    print("SEMANTIC_READINESS", replicas, successes, flush=True)


def benchmark(replicas, rates, name):
    env = dict(
        os.environ,
        TASK09_OPERATIONS="lexical,filtered,price_sort,faceted,grouped,pagination",
        TASK09_RUN_DIR=str(EVIDENCE / name),
        OPENSEARCH_URL="http://127.0.0.1:18018/engine",
        SEARCH_API_URL="http://127.0.0.1:18018",
    )
    with (EVIDENCE / (name + "-resources.log")).open("w") as resource_log:
        resource = subprocess.Popen(
            [
                "python3",
                "qualification/task18/capture_resources.py",
                "--output",
                str(EVIDENCE / (name + "-resources.jsonl")),
                "--duration",
                "420",
                "--interval",
                "15",
            ],
            cwd=ROOT,
            stdout=resource_log,
            stderr=subprocess.STDOUT,
        )
        try:
            with (EVIDENCE / (name + ".log")).open("w") as output:
                start = time.monotonic()
                result = subprocess.run(
                    [
                        "node",
                        "qualification/task09/benchmark.mjs",
                        "--duration",
                        "30",
                        "--warmup",
                        "10",
                        "--rates",
                        rates,
                    ],
                    cwd=ROOT,
                    env=env,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                )
            evidence = {
                "replicas": replicas,
                "rates": rates,
                "seconds": time.monotonic() - start,
                "exit": result.returncode,
            }
            (EVIDENCE / (name + "-execution.json")).write_text(json.dumps(evidence, indent=2))
            print("CAMPAIGN_FINISHED", name, json.dumps(evidence), flush=True)
        finally:
            resource.terminate()
            resource.wait(timeout=30)


def main():
    for replicas in (1, 2, 3, 5, 10):
        env = dict(
            os.environ,
            QUALIFICATION_REPLICAS=str(replicas),
            QUALIFICATION_PROCESSES="8",
            QUALIFICATION_POOL_SIZE="1",
            TASK18_SKEW="balanced",
        )
        print("START_REPLICA_COUNT", replicas, flush=True)
        with (EVIDENCE / f"finish-replica-v2-{replicas}-start.log").open("w") as log:
            subprocess.run(
                COMPOSE
                + [
                    "up",
                    "-d",
                    "--no-deps",
                    "--force-recreate",
                    "--scale",
                    f"qualification-api={replicas}",
                    "qualification-api",
                    "qualification-gateway",
                ],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
        ready(replicas)
        if replicas == 1:
            benchmark(replicas, "50", "finish-load-one-pod-7")
        benchmark(replicas, "100,250,500", f"finish-load-replicas-v2-{replicas}")
    ready(10)
    benchmark(10, "500", "finish-load-ten-pod-separate-v2")
    print("REPLICA_CAMPAIGNS_V2_FINISHED", flush=True)


if __name__ == "__main__":
    main()
