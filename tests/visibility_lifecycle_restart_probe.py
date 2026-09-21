"""Live public recovery proof for the bidirectional visibility lifecycle."""

import os
import sys
from typing import Any

import httpx
from sqlalchemy import create_engine

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token, provision


def headers(token: str) -> dict[str, str]:
    return {"Authorization": "Bearer " + token}


def mutation(tenant: str, event: str, active: bool, state: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "event_id": event,
        "source_id": "source",
        "tenant_id": tenant,
        "entity": {"type": "item", "id": "restart-item"},
        "domain": "lifecycle",
        "operation": "set_visibility",
        "incarnation": state["entity"]["incarnation"],
        "authority_generation": state["scope"]["authority_generation"],
        "scope_epoch": state["scope"]["scope_epoch"],
        "ordering": {
            "mode": "platform_cas",
            "expected_head_revision": state["head_revision"],
            "expected_domain_revision": state["domains"][0]["revision"],
        },
        "payload": {"active": active},
        "observed_at": "2026-09-21T00:00:00Z",
    }


def read(client: httpx.Client, token: str) -> dict[str, Any]:
    response = client.get("/v1/canonical/entities/item/restart-item", headers=headers(token))
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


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
                    json={
                        "schema_version": "1.0",
                        "event_id": "restart-create",
                        "source_id": "source",
                        "tenant_id": tenant,
                        "entity": {"type": "item", "id": "restart-item"},
                        "domain": "metadata",
                        "operation": "create",
                        "authority_generation": 1,
                        "scope_epoch": 1,
                        "ordering": {
                            "mode": "platform_cas",
                            "expected_head_revision": 0,
                            "expected_domain_revision": 0,
                        },
                        "payload": {"title": "Durable visibility"},
                        "observed_at": "2026-09-21T00:00:00Z",
                    },
                    headers=headers(token),
                )
                assert created.status_code == 202, created.text
                activated = client.post(
                    "/v1/canonical/mutations",
                    json=mutation(tenant, "restart-active", True, read(client, token)),
                    headers=headers(token),
                )
                assert activated.status_code == 202, activated.text
                unpublished = client.post(
                    "/v1/canonical/mutations",
                    json=mutation(tenant, "restart-unpublished", False, read(client, token)),
                    headers=headers(token),
                )
                assert unpublished.status_code == 202, unpublished.text
                print("active item durably unpublished before restart")
            elif mode == "after":
                state = read(client, token)
                assert state["lifecycle"] == "unpublished"
                incarnation = state["entity"]["incarnation"]
                republished = client.post(
                    "/v1/canonical/mutations",
                    json=mutation(tenant, "restart-republished", True, state),
                    headers=headers(token),
                )
                assert republished.status_code == 202, republished.text
                final = read(client, token)
                assert final["lifecycle"] == "active"
                assert final["entity"]["incarnation"] == incarnation
                assert final["domains"][0]["payload"] == {"title": "Durable visibility"}
                print("public lifecycle recovery and same-incarnation republish survived restart")
            else:
                raise AssertionError(f"unknown mode: {mode}")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
