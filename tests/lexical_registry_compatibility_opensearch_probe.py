"""Live proof that compatibility analysis succeeds while OpenSearch is stopped."""

import os
import sys

import httpx
from sqlalchemy import create_engine

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token, provision


def main() -> None:
    tenant = sys.argv[1]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        principal, version = provision(admin, tenant, "source")
        token = issue_token(settings, tenant, "source", principal, version)
        headers = {"Authorization": "Bearer " + token}
        with httpx.Client(base_url="http://api:8000", timeout=15) as client:
            ready = client.get("/health/ready")
            assert ready.status_code == 200, ready.text
            published = client.post(
                "/v1/lexical-registries/catalog-default/revisions",
                json={
                    "publication_id": "opensearch-offline-publication",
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
                },
                headers=headers,
            )
            assert published.status_code == 201, published.text
            intent = client.post(
                "/v1/lexical-registries/catalog-default/activation-intents",
                json={"activation_id": "offline-activation", "registry_revision": 1},
                headers=headers,
            )
            assert intent.status_code == 201, intent.text
            analyzed = client.post(
                "/v1/lexical-registries/catalog-default/activation-intents/"
                "offline-activation/compatibility-analyses",
                json={"analysis_id": "offline-analysis", "baseline_revision": None},
                headers=headers,
            )
            assert analyzed.status_code == 201, analyzed.text
            assert analyzed.json()["classification"] == "initial_configuration"
            recovered = client.get(
                "/v1/lexical-registries/catalog-default/activation-intents/"
                "offline-activation/compatibility-analyses/offline-analysis",
                headers=headers,
            )
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["target_revision"] == 1
            print("compatibility analysis created and recovered while OpenSearch was stopped")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
