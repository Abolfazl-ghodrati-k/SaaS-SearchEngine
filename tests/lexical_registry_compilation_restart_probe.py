"""Live proof that a compilation artifact survives PostgreSQL/API restart."""

import os
import sys

import httpx
from sqlalchemy import create_engine

from search_platform.configuration.lexical_registry_compilation import compiled_digest
from search_platform.configuration.settings import Settings
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.infrastructure.local_provision import issue_token, provision


def publication() -> dict[str, object]:
    return {
        "publication_id": "compilation-restart-publication",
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
            "pagination": {"mode": "cursor", "default_size": 20, "maximum_size": 100},
        },
    }


def main() -> None:
    mode, tenant = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        principal, version = provision(admin, tenant, "source")
        token = issue_token(settings, tenant, "source", principal, version)
        headers = {"Authorization": "Bearer " + token}
        base = "/v1/lexical-registries/catalog-default/revisions/1/compilations"
        body = {"compilation_id": "restart-compilation"}
        with httpx.Client(base_url="http://api:8000", timeout=15) as client:
            if mode == "before":
                published = client.post(
                    "/v1/lexical-registries/catalog-default/revisions",
                    json=publication(),
                    headers=headers,
                )
                assert published.status_code == 201, published.text
                compiled = client.post(base, json=body, headers=headers)
                assert compiled.status_code == 201, compiled.text
                artifact = CompiledLexicalRegistry.model_validate(
                    compiled.json()["compiled_artifact"]
                )
                assert compiled_digest(artifact) == compiled.json()["compiled_semantic_digest"]
                print("compilation artifact committed before restart")
            elif mode == "after":
                recovered = client.get(base + "/restart-compilation", headers=headers)
                assert recovered.status_code == 200, recovered.text
                artifact = CompiledLexicalRegistry.model_validate(
                    recovered.json()["compiled_artifact"]
                )
                assert compiled_digest(artifact) == recovered.json()["compiled_semantic_digest"]
                retry = client.post(base, json=body, headers=headers)
                assert retry.status_code == 200, retry.text
                assert retry.json()["duplicate"] is True
                assert retry.json()["created_at"] == recovered.json()["created_at"]
                print("compilation artifact recovered and exact retry remained idempotent")
            else:
                raise AssertionError(f"unknown mode: {mode}")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
