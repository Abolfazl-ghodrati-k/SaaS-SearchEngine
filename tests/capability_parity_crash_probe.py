"""Task 18 SIGKILL at the canonical and external-write durability boundaries."""

import os
import signal

from pydantic import SecretStr
from test_acceptance import body

from search_platform.canonical_acceptance.service import accept_item
from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import ItemCreate
from search_platform.indexing.store import claim, process
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.tenancy.authentication import verify_bearer


def kill():
    os.kill(os.getpid(), signal.SIGKILL)


if __name__ == "__main__":
    stage = os.environ["PARITY_STAGE"]
    if stage == "after_engine_write":
        settings = Settings(database_url=SecretStr(os.environ["TEST_WORKER_URL"]))
        engine = build_engine(settings)
        adapter = OpenSearch(settings)
        work = claim(engine, os.environ["PARITY_TENANT"], "parity-crash", 30)
        assert work is not None
        process(engine, adapter, work, after_write=kill)
    else:
        settings = Settings()
        engine = build_engine(settings)
        claims = verify_bearer("Bearer " + os.environ["PARITY_TOKEN"], settings)

        def checkpoint(point):
            if stage == "before_commit" and point == "before_commit":
                kill()

        accept_item(
            engine,
            claims,
            ItemCreate.model_validate(body(payload={"title": "crash catalog"})),
            "parity-crash",
            checkpoint=checkpoint,
        )
        kill()
    raise AssertionError("SIGKILL boundary was not reached")
