"""Live proof that registry activation intent survives PostgreSQL/API restart."""

import os
import sys

import httpx
from sqlalchemy import create_engine

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token, provision


def headers(token: str) -> dict[str, str]:
    return {"Authorization": "Bearer " + token}


def publication() -> dict[str, object]:
    return {
        "publication_id": "activation-restart-publication",
        "expected_head_revision": None,
        "candidate": {
            "schema_version": "1.0",
            "registry_id": "catalog-default",
            "revision": 1,
            "surface": "catalog",
            "fields": [
                {
                    "name": "title",
                    "path": "title",
                    "type": "text",
                    "searchable": True,
                    "weight": 1.0,
                }
            ],
            "pagination": {
                "mode": "cursor",
                "default_size": 20,
                "maximum_size": 100,
            },
        },
    }


def main() -> None:
    mode, tenant = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        principal, version = provision(admin, tenant, "source")
        token = issue_token(settings, tenant, "source", principal, version)
        with httpx.Client(base_url="http://api:8000", timeout=15) as client:
            if mode == "before":
                published = client.post(
                    "/v1/lexical-registries/catalog-default/revisions",
                    json=publication(),
                    headers=headers(token),
                )
                assert published.status_code == 201, published.text
                intent = client.post(
                    "/v1/lexical-registries/catalog-default/activation-intents",
                    json={"activation_id": "restart-activation", "registry_revision": 1},
                    headers=headers(token),
                )
                assert intent.status_code == 201, intent.text
                assert intent.json()["state"] == "requested"
                print("activation intent committed before restart")
            elif mode == "after":
                recovered = client.get(
                    "/v1/lexical-registries/catalog-default/activation-intents/restart-activation",
                    headers=headers(token),
                )
                assert recovered.status_code == 200, recovered.text
                assert recovered.json()["registry_revision"] == 1
                assert recovered.json()["state"] == "requested"
                retry = client.post(
                    "/v1/lexical-registries/catalog-default/activation-intents",
                    json={"activation_id": "restart-activation", "registry_revision": 1},
                    headers=headers(token),
                )
                assert retry.status_code == 200, retry.text
                assert retry.json()["duplicate"] is True
                print("activation intent recovered publicly and exact retry remained idempotent")
            else:
                raise AssertionError(f"unknown mode: {mode}")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
