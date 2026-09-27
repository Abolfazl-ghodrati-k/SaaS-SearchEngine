"""Live proof that compatibility analysis survives PostgreSQL/API restart."""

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
        "publication_id": "compatibility-restart-publication",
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
        auth = headers(token)
        base = (
            "/v1/lexical-registries/catalog-default/activation-intents/"
            "restart-activation/compatibility-analyses"
        )
        request = {"analysis_id": "restart-analysis", "baseline_revision": None}
        with httpx.Client(base_url="http://api:8000", timeout=15) as client:
            if mode == "before":
                published = client.post(
                    "/v1/lexical-registries/catalog-default/revisions",
                    json=publication(),
                    headers=auth,
                )
                assert published.status_code == 201, published.text
                intent = client.post(
                    "/v1/lexical-registries/catalog-default/activation-intents",
                    json={"activation_id": "restart-activation", "registry_revision": 1},
                    headers=auth,
                )
                assert intent.status_code == 201, intent.text
                analyzed = client.post(base, json=request, headers=auth)
                assert analyzed.status_code == 201, analyzed.text
                assert analyzed.json()["classification"] == "initial_configuration"
                print("compatibility analysis committed before restart")
            elif mode == "after":
                recovered = client.get(base + "/restart-analysis", headers=auth)
                assert recovered.status_code == 200, recovered.text
                assert recovered.json()["baseline_revision"] is None
                assert recovered.json()["target_revision"] == 1
                assert recovered.json()["classification"] == "initial_configuration"
                retry = client.post(base, json=request, headers=auth)
                assert retry.status_code == 200, retry.text
                assert retry.json()["duplicate"] is True
                assert retry.json()["created_at"] == recovered.json()["created_at"]
                print("compatibility analysis recovered and exact retry remained idempotent")
            else:
                raise AssertionError(f"unknown mode: {mode}")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
