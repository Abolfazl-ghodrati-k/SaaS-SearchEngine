"""Independent 1/2/4 consumer processes with fixed API/engine and owned workloads."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ingestion_measurements import measure_rich
from sqlalchemy import text


def run_stage(fixture, stage, consumers):
    with tempfile.TemporaryDirectory(prefix="task18-worker-scale-") as directory:
        root = Path(directory)
        processes = [
            subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).with_name("worker_scale_consumer.py")),
                    stage,
                    fixture["tenants"][0],
                    directory,
                    str(i),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            for i in range(consumers)
        ]
        try:
            deadline = time.monotonic() + 30
            while not all(root.joinpath(str(i) + ".ready").exists() for i in range(consumers)):
                if any(p.poll() is not None for p in processes) or time.monotonic() > deadline:
                    raise RuntimeError("Consumer initialization failed")
                time.sleep(0.01)
            start = time.perf_counter()
            root.joinpath("start").touch()
            for process in processes:
                _, error = process.communicate(timeout=120)
                assert process.returncode == 0, error
            rows = [
                json.loads(root.joinpath(str(i) + ".json").read_text()) for i in range(consumers)
            ]
            return time.perf_counter() - start, rows
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
            for process in processes:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
                if process.stderr is not None:
                    process.stderr.close()


def converge(fixture, consumers):
    projection, first = run_stage(fixture, "projection", consumers)
    indexing, second = run_stage(fixture, "index", consumers)
    with fixture["admin"].connect() as connection:
        names = (
            connection.execute(
                text(
                    "SELECT physical_index FROM platform.search_generation WHERE tenant_id=:t AND state IN ('building','active')"
                ),
                {"t": fixture["tenants"][0]},
            )
            .scalars()
            .all()
        )
    started = time.perf_counter()
    for name in names:
        fixture["adapter"].refresh(name)
    visibility, third = run_stage(fixture, "visibility", consumers)
    return {
        "projection_seconds": projection,
        "index_write_seconds": indexing,
        "visibility_seconds": time.perf_counter() - started,
        "consumer_processes": consumers,
        "consumer_records": first + second + third,
    }


def main():
    rows = []
    for count in (1, 2, 4):
        result = measure_rich(lambda fixture: converge(fixture, count))
        rows.append({"consumers": count, "measurements": result})
        print("WORKER_SCALE_COMPLETED", count, flush=True)
    result = {
        "scope": "independent bounded consumer processes on one four-CPU/1GiB local container; fixed database/engine and canonical API; not independent regional pods",
        "rows": rows,
        "zero_work_errors": True,
        "exact_rich_fanout_and_serving_checks": True,
    }
    name = os.environ.get("TASK18_SCALING_RESULT", "finish-independent-worker-scaling")
    assert name.startswith("finish-") and all(c.isalnum() or c == "-" for c in name)
    Path("/evidence", name + ".json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
