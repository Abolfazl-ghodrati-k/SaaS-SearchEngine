"""Kill a real worker at the external-create or serving-commit boundary."""

import os
import signal

from pydantic import SecretStr
from sqlalchemy import event

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.indexing import plan_activation, rollback
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch


def kill() -> None:
    os.kill(os.getpid(), signal.SIGKILL)


if __name__ == "__main__":
    mode = os.environ["RELEASE_CRASH_MODE"]
    stage = os.environ["RELEASE_CRASH_STAGE"]
    settings = Settings(database_url=SecretStr(os.environ["TEST_WORKER_URL"]))
    engine = build_engine(settings)
    adapter = OpenSearch(settings)
    workflow = {
        "construction": compiled_index_construction,
        "activation": plan_activation,
        "rollback": rollback,
    }[mode]
    work = workflow.claim(engine, os.environ["RELEASE_CRASH_TENANT"], "release-crash", 30)
    assert work is not None

    if mode == "construction":
        assert compiled_index_construction.process(engine, adapter, work, after_create=kill)
    else:
        table = "plan_generation_activation" if mode == "activation" else "generation_rollback"
        status = "active" if mode == "activation" else "rolled_back"

        def after_execute(connection, cursor, statement, parameters, context, executemany):
            normalized = " ".join(statement.split())
            if stage == "before_commit" and normalized.startswith(f"UPDATE platform.{table} "):
                if f"status='{status}'" in normalized:
                    kill()

        event.listen(engine, "after_cursor_execute", after_execute)
        assert workflow.process(engine, adapter, work) == status
        if stage == "after_commit":
            kill()
    raise AssertionError("Crash boundary was not reached")
