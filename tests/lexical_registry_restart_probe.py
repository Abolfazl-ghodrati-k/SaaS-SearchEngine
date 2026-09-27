"""Live proof that lexical registry head recovery survives PostgreSQL/API restart."""

import os
import sys

import httpx
from sqlalchemy import create_engine

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token, provision


def headers(token: str) -> dict[str, str]:
    return {"Authorization": "Bearer " + token}


def publication(revision: int, expected: int | None, weight: float) -> dict[str, object]:
    return {
        "publication_id": f"restart-publication-{revision}",
        "expected_head_revision": expected,
        "candidate": {
            "schema_version": "1.0",
            "registry_id": "catalog-default",
            "revision": revision,
            "surface": "catalog",
            "fields": [
                {
                    "name": "title",
                    "path": "title",
                    "type": "text",
                    "searchable": True,
                    "weight": weight,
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
                created = client.post(
                    "/v1/lexical-registries/catalog-default/revisions",
                    json=publication(1, None, 1.0),
                    headers=headers(token),
                )
                assert created.status_code == 201, created.text
                assert created.json()["revision"] == 1
                print("lexical registry revision 1 committed before restart")
            elif mode == "after":
                recovered = client.get(
                    "/v1/lexical-registries/catalog-default/head", headers=headers(token)
                )
                assert recovered.status_code == 200, recovered.text
                assert recovered.json()["revision"] == 1
                resumed = client.post(
                    "/v1/lexical-registries/catalog-default/revisions",
                    json=publication(2, recovered.json()["revision"], 2.0),
                    headers=headers(token),
                )
                assert resumed.status_code == 201, resumed.text
                first = client.get(
                    "/v1/lexical-registries/catalog-default/revisions/1",
                    headers=headers(token),
                )
                second = client.get(
                    "/v1/lexical-registries/catalog-default/revisions/2",
                    headers=headers(token),
                )
                assert first.status_code == second.status_code == 200
                assert first.json()["revision"] == 1
                assert second.json()["revision"] == 2
                assert first.json()["semantic_digest"] != second.json()["semantic_digest"]
                print("public head recovered and revisions 1 and 2 survived restart")
            else:
                raise AssertionError(f"unknown mode: {mode}")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
