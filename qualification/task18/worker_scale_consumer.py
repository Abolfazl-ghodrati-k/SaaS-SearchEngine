"""One isolated bounded consumer process for an owned measurement tenant."""

import json
import os
import sys
import time
from pathlib import Path

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.infrastructure.opensearch import OpenSearch


def main():
    stage, tenant, directory, number = sys.argv[1:]
    root = Path(directory)
    settings = Settings(database_url=os.environ["TEST_WORKER_URL"], database_pool_size=1)
    engine = build_engine(settings)
    adapter = OpenSearch(settings) if stage != "projection" else None
    try:
        check_database(engine)
        if stage == "projection":
            from search_platform.projection.store import claim_work as claim
            from search_platform.projection.worker import process_claim

            def process(work):
                return process_claim(engine, work, settings)
        elif stage == "index":
            from search_platform.indexing.store import claim
            from search_platform.indexing.store import process as handle

            def process(work):
                return handle(engine, adapter, work)
        elif stage == "visibility":
            from search_platform.indexing.visibility import claim
            from search_platform.indexing.visibility import process as handle

            def process(work):
                return handle(engine, adapter, work)
        else:
            raise ValueError(stage)
        root.joinpath(number + ".ready").touch()
        deadline = time.monotonic() + 30
        while not root.joinpath("start").exists():
            if time.monotonic() > deadline:
                raise TimeoutError("Consumer start barrier")
            time.sleep(0.01)
        start = time.perf_counter()
        cpu = time.process_time()
        completed = 0
        while True:
            work = claim(engine, tenant, "scale-" + number)
            if work is None:
                break
            assert process(work)
            completed += 1
            if completed > 10000:
                raise RuntimeError("Owned work exceeded measurement bound")
        root.joinpath(number + ".json").write_text(
            json.dumps(
                {
                    "stage": stage,
                    "completed": completed,
                    "seconds": time.perf_counter() - start,
                    "cpu_seconds": time.process_time() - cpu,
                    "pool": 1,
                }
            )
        )
    finally:
        if adapter is not None:
            adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
