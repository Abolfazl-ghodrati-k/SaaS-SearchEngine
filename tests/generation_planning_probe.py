"""Live generation-plan restart and OpenSearch-outage qualification."""

import os
import sys

import httpx
from sqlalchemy import create_engine, text

from search_platform.configuration.serving_baseline import semantic_digest
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token

PLANS = "/v1/lexical-registries/catalog-default/activation-intents/activation-1/generation-plans"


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
        headers = {"Authorization": "Bearer " + token}
        body = {
            "plan_id": "plan-1",
            "compatibility_analysis_id": "analysis-1",
        }
        with httpx.Client(base_url="http://api:8000", timeout=30, headers=headers) as client:
            if mode in ("before", "offline"):
                created = client.post(PLANS, json=body)
                assert created.status_code == 201, created.text
                assert created.json()["duplicate"] is False
            recovered = client.get(PLANS + "/plan-1")
            assert recovered.status_code == 200, recovered.text
            plan = recovered.json()
            assert plan["compatibility_analysis_id"] == "analysis-1"
            assert plan["baseline_kind"] == "legacy_fixed_runtime"
            assert plan["compatibility_classification"] == "rebuild_required"
            assert plan["planning_policy_version"] == "generation-planning/1.0"
            assert plan["transition"] == "construct_generation"
            assert "generation_id" not in plan
            retry = client.post(PLANS, json=body)
            assert retry.status_code == 200, retry.text
            assert retry.json() == {**plan, "duplicate": True}
            digest = semantic_digest(plan)
            if mode == "after":
                assert arguments == [digest], "public plan changed across restart"
                print("PostgreSQL/API restart preserved exact public plan and idempotency")
            elif mode == "offline":
                print("generation-plan creation and recovery passed with OpenSearch stopped")
            elif mode != "before":
                raise AssertionError(mode)
            print("PLAN_DIGEST=" + digest)
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
