"""Live restart proof for durable safe generation activation."""

import os
import sys
from uuid import UUID, uuid4

import httpx
from generation_test_support import prepare_legacy_fixture as prepare
from generation_validation_restart_probe import (
    _catch_up,
    _create,
    _due,
    _finish_validation,
    _project,
)
from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.indexing.activation import activate
from search_platform.indexing.document import index_name
from search_platform.indexing.generations import create
from search_platform.indexing.rebuild import claim as claim_rebuild
from search_platform.indexing.rebuild import process as process_rebuild
from search_platform.indexing.rebuild import request as request_rebuild
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.validation import request as request_validation
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.tenancy.authentication import verify_bearer


def _validated(admin, runtime, worker, adapter, claims, tenant: str) -> UUID:
    generation = create(admin, tenant)
    prepare(worker, adapter, tenant, generation)
    request_rebuild(runtime, claims, generation)
    while True:
        _due(admin, tenant, "generation_rebuild")
        rebuild = claim_rebuild(worker, tenant, "activation-restart-rebuild")
        assert rebuild is not None
        result = process_rebuild(worker, rebuild)
        while index := claim_index(worker, tenant, "activation-restart-index"):
            assert process_index(worker, adapter, index)
        if result == "rebuilt":
            break
    _catch_up(admin, worker, adapter, runtime, claims, tenant, generation)
    adapter.request("POST", f"/{index_name(generation)}/_refresh").raise_for_status()
    request_validation(runtime, claims, generation)
    _finish_validation(admin, worker, adapter, tenant)
    return generation


def main() -> None:
    mode, tenant = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    runtime = create_engine(os.environ["DATABASE_URL"])
    worker = create_engine(os.environ["TEST_WORKER_URL"])
    adapter = OpenSearch(settings)
    try:
        if mode == "before":
            principal, version = provision(admin, tenant, "source")
            token = issue_token(settings, tenant, "source", principal, version)
            claims = verify_bearer("Bearer " + token, settings)
            _create(token, "activation-restart")
            with admin.begin() as connection:
                connection.execute(
                    text("""UPDATE platform.canonical_item SET lifecycle='active'
                      WHERE tenant_id=:tenant"""),
                    {"tenant": tenant},
                )
            _project(worker, tenant)
            old = _validated(admin, runtime, worker, adapter, claims, tenant)
            activate(runtime, claims, old, uuid4())
            candidate = _validated(admin, runtime, worker, adapter, claims, tenant)
            result = activate(runtime, claims, candidate, uuid4())
            assert result.previous_generation_id == str(old)
            print(candidate)
        elif mode == "after":
            with admin.connect() as connection:
                row = connection.execute(
                    text("""SELECT a.generation_id,a.previous_generation_id,
                      g.state AS active_state,p.state AS previous_state,
                      s.principal_id,s.credential_version
                      FROM platform.generation_activation a
                      JOIN platform.search_generation g
                        ON (g.placement_bucket,g.tenant_id,g.generation_id)=
                           (a.placement_bucket,a.tenant_id,a.generation_id)
                      JOIN platform.search_generation p
                        ON (p.placement_bucket,p.tenant_id,p.generation_id)=
                           (a.placement_bucket,a.tenant_id,a.previous_generation_id)
                      JOIN platform.source_registration s
                        ON s.tenant_id=a.tenant_id AND s.source_id='source'
                      WHERE a.tenant_id=:tenant ORDER BY a.activated_at DESC LIMIT 1"""),
                    {"tenant": tenant},
                ).one()
                audit_count = connection.execute(
                    text("""SELECT count(*) FROM platform.generation_activation
                      WHERE tenant_id=:tenant"""),
                    {"tenant": tenant},
                ).scalar_one()
            assert row.active_state == "active" and row.previous_state == "retained"
            assert audit_count == 2
            token = issue_token(
                settings, tenant, "source", row.principal_id, row.credential_version
            )
            response = httpx.get(
                "http://api:8000/v1/search",
                params={"q": "activation"},
                headers={"Authorization": "Bearer " + token},
                timeout=15,
            )
            assert response.status_code == 200, response.text
            assert response.json()["items"] == [
                {"item_id": "activation-restart", "title": "Validation activation-restart"}
            ]
            print("activation serving state, retention, audit, and search survived restart")
        else:
            raise AssertionError(f"unknown mode: {mode}")
    finally:
        adapter.close()
        runtime.dispose()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
