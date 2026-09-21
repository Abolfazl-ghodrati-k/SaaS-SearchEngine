"""Live proof that public canonical CAS recovery survives service restart."""

import os
import sys

import httpx
from sqlalchemy import create_engine

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token, provision


def headers(token: str) -> dict[str, str]:
    return {"Authorization": "Bearer " + token}


def mutation(tenant: str, event: str, operation: str, title: str, state=None):
    value = {
        "schema_version": "1.0",
        "event_id": event,
        "source_id": "source",
        "tenant_id": tenant,
        "entity": {"type": "item", "id": "restart-item"},
        "domain": "metadata",
        "operation": operation,
        "authority_generation": 1,
        "scope_epoch": 1,
        "ordering": {
            "mode": "platform_cas",
            "expected_head_revision": 0 if state is None else state["head_revision"],
            "expected_domain_revision": 0 if state is None else state["domains"][0]["revision"],
        },
        "payload": {"title": title},
        "observed_at": "2026-09-21T00:00:00Z",
    }
    if state is not None:
        value["incarnation"] = state["entity"]["incarnation"]
    return value


def main() -> None:
    mode, tenant = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        principal, version = provision(admin, tenant, "source")
        token = issue_token(settings, tenant, "source", principal, version)
        with httpx.Client(base_url="http://api:8000", timeout=15) as client:
            if mode == "before":
                created = client.post(
                    "/v1/canonical/mutations",
                    json=mutation(tenant, "restart-create", "create", "Before restart"),
                    headers=headers(token),
                )
                assert created.status_code == 202, created.text
                entity = client.get(
                    "/v1/canonical/entities/item/restart-item", headers=headers(token)
                )
                assert entity.status_code == 200, entity.text
                replaced = client.post(
                    "/v1/canonical/mutations",
                    json=mutation(
                        tenant,
                        "restart-replace",
                        "replace",
                        "Durable before restart",
                        entity.json(),
                    ),
                    headers=headers(token),
                )
                assert replaced.status_code == 202, replaced.text
                print("canonical state committed before restart")
            elif mode == "after":
                entity = client.get(
                    "/v1/canonical/entities/item/restart-item", headers=headers(token)
                )
                checkpoint = client.get(
                    "/v1/canonical/scopes/items/checkpoint", headers=headers(token)
                )
                assert entity.status_code == checkpoint.status_code == 200
                state = entity.json()
                assert state["head_revision"] == 2
                assert state["domains"][0]["payload"] == {"title": "Durable before restart"}
                assert checkpoint.json()["mutation_revision"] == 2
                resumed = client.post(
                    "/v1/canonical/mutations",
                    json=mutation(
                        tenant, "restart-resumed", "replace", "Recovered after restart", state
                    ),
                    headers=headers(token),
                )
                assert resumed.status_code == 202, resumed.text
                assert resumed.json()["result"]["head_revision"] == 3
                print("public CAS basis recovered and mutation resumed after restart")
            else:
                raise AssertionError(f"unknown mode: {mode}")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
