"""Live proof that compilation succeeds while OpenSearch is stopped."""

import os
import sys

import httpx
from lexical_registry_compilation_restart_probe import publication
from sqlalchemy import create_engine

from search_platform.configuration.lexical_registry_compilation import compiled_digest
from search_platform.configuration.settings import Settings
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.infrastructure.local_provision import issue_token, provision


def main() -> None:
    tenant = sys.argv[1]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        principal, version = provision(admin, tenant, "source")
        token = issue_token(settings, tenant, "source", principal, version)
        headers = {"Authorization": "Bearer " + token}
        base = "/v1/lexical-registries/catalog-default/revisions/1/compilations"
        with httpx.Client(base_url="http://api:8000", timeout=15) as client:
            ready = client.get("/health/ready")
            assert ready.status_code == 200, ready.text
            published = client.post(
                "/v1/lexical-registries/catalog-default/revisions",
                json=publication(),
                headers=headers,
            )
            assert published.status_code == 201, published.text
            compiled = client.post(
                base,
                json={"compilation_id": "offline-compilation"},
                headers=headers,
            )
            assert compiled.status_code == 201, compiled.text
            recovered = client.get(base + "/offline-compilation", headers=headers)
            assert recovered.status_code == 200, recovered.text
            artifact = CompiledLexicalRegistry.model_validate(recovered.json()["compiled_artifact"])
            assert compiled_digest(artifact) == recovered.json()["compiled_semantic_digest"]
            print("compilation created and recovered while OpenSearch was stopped")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
