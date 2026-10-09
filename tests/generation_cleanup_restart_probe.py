"""Real process death across durable intent and external deletion boundaries."""

import os
from uuid import UUID

from pydantic import SecretStr

from search_platform.configuration.settings import Settings
from search_platform.indexing import cleanup
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.tenancy.authentication import verify_bearer


def checkpoint(stage: str) -> None:
    if stage == os.environ["CLEANUP_CRASH_STAGE"]:
        os._exit(23)


if __name__ == "__main__":
    settings = Settings()
    generation = UUID(os.environ["CLEANUP_GENERATION"])
    if os.environ["CLEANUP_MODE"] == "request":
        engine = build_engine(settings)
        cleanup.request(
            engine,
            verify_bearer("Bearer " + os.environ["CLEANUP_TOKEN"], settings),
            generation,
            UUID(os.environ["CLEANUP_ID"]),
            "cleanup-crash-probe",
            checkpoint=checkpoint,
        )
        checkpoint("after_persistence")
    else:
        settings.database_url = SecretStr(os.environ["TEST_WORKER_URL"])
        engine = build_engine(settings)
        adapter = OpenSearch(settings)
        original = adapter.request

        def crash_during_delete(method, path, **kwargs):
            response = original(method, path, **kwargs)
            if method == "DELETE":
                checkpoint("during_delete")
            return response

        adapter.request = crash_during_delete
        work = cleanup.claim(engine, os.environ["CLEANUP_TENANT"], "crash-probe")
        assert work is not None
        assert cleanup.process(engine, adapter, work, checkpoint=checkpoint)
