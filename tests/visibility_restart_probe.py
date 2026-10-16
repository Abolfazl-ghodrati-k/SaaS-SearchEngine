"""Live storage outage/restart proof for outstanding visibility work."""

import os
import sys

import httpx
from generation_test_support import prepare_legacy_fixture as prepare
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from test_acceptance import body

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import index_name
from search_platform.indexing.generations import create, seed
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim, process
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
                json=body(),
                headers={"Authorization": "Bearer " + token},
                timeout=10,
            )
            assert accepted.status_code == 202
            projection = claim_work(worker, tenant, "visibility-restart", 30)
            assert projection is not None
            complete_work(worker, projection, read_snapshot(worker, projection))
            generation = create(admin, tenant)
            prepare(worker, adapter, tenant, generation)
            seed(worker, tenant, generation)
            adapter.request(
                "PUT",
                f"/{index_name(generation)}/_settings",
                json={"index.refresh_interval": "-1"},
            ).raise_for_status()
            index = claim_index(worker, tenant, "visibility-restart", 30)
            assert index is not None and process_index(worker, adapter, index)
            visibility = claim(worker, tenant, "visibility-restart", 30)
            assert visibility is not None and not process(worker, adapter, visibility)
            with admin.connect() as connection:
                row = connection.execute(
                    text("SELECT state FROM platform.visibility_work WHERE tenant_id=:tenant"),
                    {"tenant": tenant},
                ).one()
                assert row.state == "retry_wait"
            print(generation)
        else:
            with admin.begin() as connection:
                row = connection.execute(
                    text("""SELECT generation_id,state FROM platform.visibility_work
                      WHERE tenant_id=:tenant"""),
                    {"tenant": tenant},
                ).one()
                assert row.state == "retry_wait"
                connection.execute(
                    text("""UPDATE platform.visibility_work SET next_attempt_at=clock_timestamp()
                      WHERE tenant_id=:tenant"""),
                    {"tenant": tenant},
                )
            adapter.request("POST", f"/{index_name(row.generation_id)}/_refresh").raise_for_status()
            visibility = claim(worker, tenant, "visibility-recovered", 30)
            assert visibility is not None and process(worker, adapter, visibility)
            with admin.connect() as connection:
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.visibility_progress WHERE tenant_id=:tenant"
                        ),
                        {"tenant": tenant},
                    ).scalar_one()
                    == 1
                )
            print("outstanding visibility work survived and completed")
    finally:
        adapter.close()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
