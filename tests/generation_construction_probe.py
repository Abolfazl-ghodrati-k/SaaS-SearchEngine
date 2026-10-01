"""Live generation-construction restart and OpenSearch-outage qualification."""

import os
import sys

import httpx
from sqlalchemy import create_engine, text

from search_platform.configuration.serving_baseline import semantic_digest
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token

GENERATION = (
    "/v1/lexical-registries/catalog-default/activation-intents/activation-1/"
    "generation-plans/plan-1/generation"
)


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
                created = client.post(GENERATION, json={})
                assert created.status_code == 201, created.text
                assert created.json()["duplicate"] is False
            recovered = client.get(GENERATION)
            assert recovered.status_code == 200, recovered.text
            generation = recovered.json()
            assert generation["generation_plan_id"] == "plan-1"
            assert generation["state"] == "creating"
            assert generation["version"] == generation["epoch"] == 1
            assert generation["planned_transition"] == "construct_generation"
            retry = client.post(GENERATION, json={})
            assert retry.status_code == 200, retry.text
            assert retry.json() == {**generation, "duplicate": True}
            digest = semantic_digest(generation)
            if mode == "after":
                assert arguments == [digest], "constructed generation changed across restart"
                print("PostgreSQL/API restart preserved exact generation identity and provenance")
            elif mode == "offline":
                print("generation construction and recovery passed with OpenSearch stopped")
            elif mode != "before":
                raise AssertionError(mode)
            print("CONSTRUCTION_DIGEST=" + digest)
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
