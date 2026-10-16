"""Live-container outage/restart probe; run through scripts/index-outage.ps1."""

import os
import sys
import time

import httpx
from generation_test_support import prepare_legacy_fixture as prepare
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from test_acceptance import body

from search_platform.configuration.settings import Settings
from search_platform.indexing.generations import create, seed
from search_platform.indexing.store import claim, process
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import claim_work, complete_work, read_snapshot


def main():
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
            assert accepted.status_code == 202, accepted.status_code
            pending = claim_work(worker, tenant, "outage-probe", 30)
            if pending:
                complete_work(worker, pending, read_snapshot(worker, pending))
            for _ in range(30):
                with admin.connect() as connection:
                    count = connection.execute(
                        text(
                            "SELECT count(*) FROM platform.item_materialization WHERE tenant_id=:tenant"
                        ),
                        {"tenant": tenant},
                    ).scalar_one()
                if count:
                    break
                time.sleep(1)
            assert count == 1
            generation = create(admin, tenant)
            prepare(worker, adapter, tenant, generation)
            seed(worker, tenant, generation)
        elif mode == "down":
            work = claim(worker, tenant, "outage-probe", 30)
            assert work and not process(worker, adapter, work)
            with admin.connect() as connection:
                row = connection.execute(
                    text(
                        "SELECT state,last_error_code FROM platform.index_work WHERE tenant_id=:tenant"
                    ),
                    {"tenant": tenant},
                ).one()
                assert row.state == "retry_wait" and row.last_error_code == "ENGINE_UNAVAILABLE"
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.index_progress WHERE tenant_id=:tenant"
                        ),
                        {"tenant": tenant},
                    ).scalar_one()
                    == 0
                )
            # Canonical acceptance remains live while OpenSearch is actually stopped.
            principal, version = provision(admin, tenant, "source")
            token = issue_token(settings, tenant, "source", principal, version)
            response = httpx.post(
                "http://api:8000/v1/canonical/mutations",
                json=body(event_id="during-outage", entity={"type": "item", "id": "during-outage"}),
                headers={"Authorization": "Bearer " + token},
                timeout=10,
            )
            assert response.status_code == 202
        else:
            adapter.ready()
            with admin.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE platform.index_work SET next_attempt_at=clock_timestamp() WHERE tenant_id=:tenant AND state='retry_wait'"
                    ),
                    {"tenant": tenant},
                )
            while (work := claim(worker, tenant, "recovered-probe", 30)) is not None:
                assert process(worker, adapter, work)
            with admin.connect() as connection:
                progress = (
                    connection.execute(
                        text(
                            "SELECT * FROM platform.index_progress WHERE tenant_id=:tenant AND item_id='same-item'"
                        ),
                        {"tenant": tenant},
                    )
                    .mappings()
                    .one()
                )
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:tenant"
                        ),
                        {"tenant": tenant},
                    ).scalar_one()
                    == 2
                )
                assert (
                    connection.execute(
                        text(
                            "SELECT state FROM platform.index_work WHERE tenant_id=:tenant AND item_id='same-item'"
                        ),
                        {"tenant": tenant},
                    ).scalar_one()
                    == "completed"
                )
            stored = adapter.get(progress["generation_id"], tenant, "same-item")
            assert stored["_version"] == progress["projection_revision"] == 1
        print(mode + ": verified")
    finally:
        adapter.close()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
