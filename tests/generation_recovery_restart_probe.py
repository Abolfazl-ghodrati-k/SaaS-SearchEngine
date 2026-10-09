"""Real process termination inside recovery durability units."""

import os
from uuid import UUID

from pydantic import SecretStr

from search_platform.configuration.settings import Settings
from search_platform.contracts.generation_abandonment import GenerationAbandonmentRequest
from search_platform.indexing import abandonment, catchup, validation
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.tenancy.authentication import verify_bearer


def die(*args, **kwargs):
    os._exit(23)


if __name__ == "__main__":
    mode = os.environ["RECOVERY_MODE"]
    stage = os.environ["RECOVERY_STAGE"]
    settings = Settings()
    tenant = os.environ["RECOVERY_TENANT"]
    if mode in ("catchup_request", "validation_request", "abandon"):
        engine = build_engine(settings)
        claims = verify_bearer("Bearer " + os.environ["RECOVERY_TOKEN"], settings)
        if mode == "abandon":
            abandonment.request(
                engine,
                claims,
                UUID(os.environ["RECOVERY_GENERATION"]),
                GenerationAbandonmentRequest(
                    abandonment_id=UUID(os.environ["RECOVERY_ID"]), reason="operator_stopped"
                ),
                "abandon-crash",
                checkpoint=lambda s: die() if s == stage else None,
            )
        else:
            module = catchup if mode == "catchup_request" else validation
            if stage == "before_commit":
                module._plan_status = die
            args = (engine, claims, "catalog-default", "activation-1", "plan-1", "recovery-crash")
            if mode == "catchup_request":
                catchup.request_plan(
                    *args,
                    catchup_id=UUID(os.environ["RECOVERY_ID"]),
                    supersedes_id=UUID(os.environ["RECOVERY_PARENT"]),
                )
            else:
                validation.request_plan(
                    *args,
                    validation_id=UUID(os.environ["RECOVERY_ID"]),
                    supersedes_id=UUID(os.environ["RECOVERY_PARENT"]),
                    catchup_id=UUID(os.environ["RECOVERY_CATCHUP"]),
                )
        die()
    else:
        settings.database_url = SecretStr(os.environ["TEST_WORKER_URL"])
        engine = build_engine(settings)
        adapter = OpenSearch(settings)
        if mode == "construction_worker":
            from search_platform.configuration import compiled_index_construction

            work = compiled_index_construction.claim(engine, tenant, "creation-crash")
            assert work is not None
            compiled_index_construction.process(engine, adapter, work, after_create=die)
            die()
        module = catchup if mode == "catchup_worker" else validation
        work = module.claim(engine, tenant, "recovery-crash")
        assert work is not None
        if stage == "completion":
            original = module._close

            def before_completion_commit(*args, **kwargs):
                result = original(*args, **kwargs)
                die()
                return result

            module._close = before_completion_commit
        if mode == "catchup_worker":
            catchup.process(
                engine, work, checkpoint=die if stage == "enqueue" else None, adapter=adapter
            )
        else:
            validation.process(engine, adapter, work)
        die()
