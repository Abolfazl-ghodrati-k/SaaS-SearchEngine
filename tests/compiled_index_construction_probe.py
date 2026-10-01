"""Live Task 8 restart, outage, and lost-response recovery qualification."""

import os
import sys
import time

import httpx
from sqlalchemy import create_engine, text

from search_platform.configuration.serving_baseline import semantic_digest
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token

RESOURCE = (
    "/v1/lexical-registries/catalog-default/activation-intents/activation-1/"
    "generation-plans/plan-1/generation/compiled-index"
)


def wait_completed(client: httpx.Client) -> dict[str, object]:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        response = client.get(RESOURCE)
        assert response.status_code == 200, response.text
        value = response.json()
        if value["status"] == "completed":
            return value
        assert value["status"] in ("pending", "constructing", "retry_wait")
        time.sleep(1)
    raise AssertionError("compiled index construction did not complete")


def main() -> None:
    mode, tenant, *arguments = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        with admin.connect() as connection:
            principal, version = connection.execute(
                text("""SELECT principal_id,credential_version
                  FROM platform.source_registration
                  WHERE tenant_id=:tenant AND source_id='source'"""),
                {"tenant": tenant},
            ).one()
        token = issue_token(settings, tenant, "source", principal, version)
        headers = {"Authorization": "Bearer " + token, "Idempotency-Key": "plan-1"}
        with httpx.Client(base_url="http://api:8000", timeout=30, headers=headers) as client:
            if mode in ("before", "offline"):
                requested = client.post(RESOURCE, json={})
                assert requested.status_code == 202, requested.text
                assert requested.json()["duplicate"] is False
            if mode == "offline":
                state = client.get(RESOURCE)
                assert state.status_code == 200, state.text
                assert state.json()["status"] in ("pending", "constructing", "retry_wait")
                with admin.connect() as connection:
                    assert (
                        connection.execute(
                            text("""SELECT state FROM platform.search_generation
                          WHERE tenant_id=:tenant AND generation_id=:generation"""),
                            {
                                "tenant": tenant,
                                "generation": state.json()["generation_id"],
                            },
                        ).scalar_one()
                        == "creating"
                    )
                print("OpenSearch outage retained unambiguous retryable construction state")
                return

            value = wait_completed(client)
            assert value["generation_version"] == value["generation_epoch"] == 1
            with admin.connect() as connection:
                generation = connection.execute(
                    text("""SELECT state,version,epoch,physical_index
                      FROM platform.search_generation
                      WHERE tenant_id=:tenant AND generation_id=:generation"""),
                    {"tenant": tenant, "generation": value["generation_id"]},
                ).one()
            assert generation == ("building", 2, 1, value["physical_index"])
            digest = semantic_digest(value)
            retry = client.post(RESOURCE, json={})
            assert retry.status_code == 200, retry.text
            assert retry.json() == {**value, "duplicate": True}
            if mode == "after":
                assert arguments == [digest], "construction evidence changed across restart"
                print("PostgreSQL/API/indexer restart preserved exact completed construction")
            elif mode == "recovered":
                print("OpenSearch recovery adopted and verified the exact durable index")
            elif mode != "before":
                raise AssertionError(mode)
            print("COMPILED_INDEX_DIGEST=" + digest)
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
