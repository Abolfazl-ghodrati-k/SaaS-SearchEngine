"""PostgreSQL restart and reconciliation lease recovery proof."""

import os
import sys

import httpx
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from test_acceptance import body

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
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
                json=body(event_id="reconciliation-restart"),
                headers={"Authorization": "Bearer " + token},
                timeout=10,
            )
            assert response.status_code == 202, response.text
            assert request_items(worker, tenant, "source", ["same-item"], "restart_proof") == 1
            work = claim(worker, tenant, "crashed-reconciler", 1)
            assert work is not None and work["attempts"] == 1
            print(work["work_id"])
        else:
            work = claim(worker, tenant, "recovered-reconciler", 30)
            assert work is not None and work["attempts"] == 2
            assert evaluate(worker, adapter, work)
            with admin.connect() as connection:
                row = connection.execute(
                    text("""SELECT state,attempts,reason FROM platform.reconciliation_work
                    WHERE tenant_id=:tenant"""),
                    {"tenant": tenant},
                ).one()
                assert row.attempts == 2 and row.reason == "restart_proof"
                assert row.state == "repair_enqueued"
            print("reconciliation lease, intent, and result survived PostgreSQL restart")
    finally:
        adapter.close()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
