"""Already-started bounded worker process for six normal measurement stages."""

import json
import os
import sys
import time
from pathlib import Path

from search_platform.configuration.settings import Settings
from search_platform.indexing.store import claim as index_claim
from search_platform.indexing.store import process as index_process
from search_platform.indexing.visibility import (
    claim as visibility_claim,
)
from search_platform.indexing.visibility import (
    process as visibility_process,
)
from search_platform.infrastructure.database import build_engine, check_database
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import claim_work
from search_platform.projection.worker import process_claim


def main():
    tenant, directory, number = sys.argv[1:4]
    stages = int(sys.argv[4]) if len(sys.argv) > 4 else 6
    root = Path(directory)
    settings = Settings(database_url=os.environ["TEST_WORKER_URL"], database_pool_size=1)
    engine = build_engine(settings)
    adapter = OpenSearch(settings)
    try:
        check_database(engine)
        adapter.ready()
        root.joinpath(number + ".ready").touch()
        for phase in range(stages):
            stage = ("projection", "index", "visibility")[phase % 3]
            deadline = time.monotonic() + 180
            while not root.joinpath("start-" + str(phase)).exists():
                if time.monotonic() > deadline:
                    raise TimeoutError("Persistent consumer stage barrier")
                time.sleep(0.01)
            began = time.perf_counter()
            cpu = time.process_time()
            completed = 0
            failed_attempts = 0
            while True:
                if stage == "projection":
                    work = claim_work(engine, tenant, "persistent-" + number)
                    if work is None:
                        break
                    succeeded = process_claim(engine, work, settings)
                else:
                    claim, process = (
                        (index_claim, index_process)
                        if stage == "index"
                        else (visibility_claim, visibility_process)
                    )
                    work = claim(engine, tenant, "persistent-" + number)
                    if work is None:
                        break
                    succeeded = process(engine, adapter, work)
                if not succeeded:
                    failed_attempts += 1
                    if failed_attempts > 100:
                        raise RuntimeError("Owned measurement exceeded failed-attempt bound")
                    # The normal processor has persisted its retry fence. Keep
                    # that failure observable and honor its bounded backoff.
                    attempt = work.attempts if stage == "projection" else int(work["attempts"])
                    time.sleep(min(60, 2 ** min(attempt, 6)))
                    continue
                completed += 1
                if completed > 10000:
                    raise RuntimeError("Owned measurement exceeded work bound")
            value = dict(
                phase=phase,
                stage=stage,
                completed=completed,
                failed_attempts=failed_attempts,
                seconds=time.perf_counter() - began,
                cpu_seconds=time.process_time() - cpu,
                pool=1,
            )
            destination = root.joinpath(str(phase) + "-" + number + ".json")
            temporary = destination.with_suffix(".tmp")
            temporary.write_text(json.dumps(value))
            temporary.replace(destination)
    finally:
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
