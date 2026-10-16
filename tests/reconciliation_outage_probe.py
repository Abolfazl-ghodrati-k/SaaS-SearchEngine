"""Live OpenSearch outage/recovery proof for durable reconciliation."""

import os
import sys

import httpx
from generation_test_support import activate_legacy_fixture as activate
from generation_test_support import prepare_legacy_fixture as prepare
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from test_acceptance import body

from search_platform.configuration.settings import Settings
from search_platform.indexing.generations import create, seed
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim as claim_visibility
from search_platform.indexing.visibility import process as process_visibility
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import claim_work, complete_work, read_snapshot
from search_platform.reconciliation.store import claim, evaluate, request_items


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
            response = httpx.post(
                "http://api:8000/v1/canonical/mutations",
                json=body(event_id="reconciliation-outage"),
                headers={"Authorization": "Bearer " + token},
                timeout=10,
            )
            assert response.status_code == 202, response.text
            with admin.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE platform.canonical_item SET lifecycle='active' WHERE tenant_id=:tenant"
                    ),
                    {"tenant": tenant},
                )
            projection = claim_work(worker, tenant, "outage-projection")
            assert projection is not None
            complete_work(worker, projection, read_snapshot(worker, projection))
            generation = create(admin, tenant)
            prepare(worker, adapter, tenant, generation)
            seed(worker, tenant, generation)
            index = claim_index(worker, tenant, "outage-index")
            assert index is not None and process_index(worker, adapter, index)
            adapter.request("POST", f"/sp-title-v1-{generation.hex}/_refresh").raise_for_status()
            visibility = claim_visibility(worker, tenant, "outage-visible")
            assert visibility is not None and process_visibility(worker, adapter, visibility)
            activate(admin, tenant, generation)
            assert request_items(worker, tenant, "source", ["same-item"], "outage_proof") == 1
            print(generation)
        elif mode == "outage":
            work = claim(worker, tenant, "outage-reconciler")
            assert work is not None
            assert evaluate(worker, adapter, work)
            with admin.connect() as connection:
                row = connection.execute(
                    text("""SELECT state,last_error_code FROM platform.reconciliation_work
                    WHERE tenant_id=:tenant AND reason='outage_proof'"""),
                    {"tenant": tenant},
                ).one()
                assert row == ("retry_wait", "ENGINE_UNAVAILABLE")
            print("outage retained retryable reconciliation work")
        else:
            with admin.begin() as connection:
                connection.execute(
                    text("""UPDATE platform.reconciliation_work SET next_attempt_at=clock_timestamp()
                    WHERE tenant_id=:tenant AND reason='outage_proof'"""),
                    {"tenant": tenant},
                )
            work = claim(worker, tenant, "recovered-reconciler")
            assert work is not None and evaluate(worker, adapter, work)
            with admin.connect() as connection:
                assert (
                    connection.execute(
                        text("""SELECT state FROM platform.reconciliation_work
                    WHERE tenant_id=:tenant AND reason='outage_proof'"""),
                        {"tenant": tenant},
                    ).scalar_one()
                    == "healthy"
                )
            print("reconciliation recovered after OpenSearch returned")
    finally:
        adapter.close()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
