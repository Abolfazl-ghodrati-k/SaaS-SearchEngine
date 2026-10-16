"""Live PostgreSQL/OpenSearch restart proof for public search state."""

import os
import sys

import httpx
from generation_test_support import activate_legacy_fixture as activate
from generation_test_support import prepare_legacy_fixture as prepare
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from test_acceptance import body

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import index_name
from search_platform.indexing.generations import create, seed
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim as claim_visibility
from search_platform.indexing.visibility import process as process_visibility
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import claim_work, complete_work, read_snapshot


def main() -> None:
    mode, tenant = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    worker = build_engine(Settings(database_url=SecretStr(os.environ["TEST_WORKER_URL"])))
    adapter = OpenSearch(settings)
    try:
        if mode == "before":
            principal, version = provision(admin, tenant, "source")
            token = issue_token(settings, tenant, "source", principal, version)
            accepted = httpx.post(
                "http://api:8000/v1/canonical/mutations",
                json=body(
                    event_id="search-restart-event",
                    entity={"type": "item", "id": "search-restart-item"},
                    payload={"title": "Durable restart catalog"},
                ),
                headers={"Authorization": "Bearer " + token},
                timeout=10,
            )
            assert accepted.status_code == 202, accepted.text
            with admin.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE platform.canonical_item SET lifecycle='active' "
                        "WHERE tenant_id=:tenant"
                    ),
                    {"tenant": tenant},
                )
            projection = claim_work(worker, tenant, "search-restart")
            assert projection is not None
            complete_work(worker, projection, read_snapshot(worker, projection))
            generation = create(admin, tenant)
            prepare(worker, adapter, tenant, generation)
            seed(worker, tenant, generation)
            index = claim_index(worker, tenant, "search-restart")
            assert index is not None and process_index(worker, adapter, index)
            adapter.request("POST", f"/{index_name(generation)}/_refresh").raise_for_status()
            visibility = claim_visibility(worker, tenant, "search-restart")
            assert visibility is not None and process_visibility(worker, adapter, visibility)
            activate(admin, tenant, generation)
            print(generation)
        else:
            with admin.connect() as connection:
                row = connection.execute(
                    text("""SELECT s.principal_id,s.credential_version,g.generation_id
                    FROM platform.source_registration s JOIN platform.search_generation g
                      ON g.tenant_id=s.tenant_id
                    WHERE s.tenant_id=:tenant AND s.source_id='source' AND g.state='active'"""),
                    {"tenant": tenant},
                ).one()
            token = issue_token(
                settings, tenant, "source", row.principal_id, row.credential_version
            )
            response = httpx.get(
                "http://api:8000/v1/search",
                params={"q": "restart"},
                headers={"Authorization": "Bearer " + token},
                timeout=10,
            )
            assert response.status_code == 200, response.text
            assert response.json() == {
                "items": [{"item_id": "search-restart-item", "title": "Durable restart catalog"}]
            }
            print("active generation and visible search result survived storage restart")
    finally:
        adapter.close()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
