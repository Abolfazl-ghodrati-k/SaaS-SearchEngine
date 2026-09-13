"""Two-stage actual HTTP/container restart proof; invoked by restart-persistence.ps1."""

import json
import os
import sys
import time

import httpx
from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token, provision

TABLES = (
    "item_materialization",
    "outbox",
    "mutation_journal",
    "mutation_receipt",
    "canonical_item",
)


def main():
    mode, tenant = sys.argv[1:3]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        if mode == "prepare":
            principal, version = provision(admin, tenant, "source")
        else:
            with admin.connect() as connection:
                row = connection.execute(
                    text(
                        "SELECT principal_id,credential_version FROM platform.source_registration "
                        "WHERE tenant_id=:tenant AND source_id='source'"
                    ),
                    {"tenant": tenant},
                ).one()
                principal, version = row
        token = issue_token(settings, tenant, "source", principal, version)
        headers = {"Authorization": f"Bearer {token}"}
        body = {
            "schema_version": "1.0",
            "event_id": "restart-event",
            "source_id": "source",
            "entity": {"type": "item", "id": "restart-item"},
            "domain": "metadata",
            "operation": "create",
            "authority_generation": 1,
            "scope_epoch": 1,
            "ordering": {
                "mode": "platform_cas",
                "expected_head_revision": 0,
                "expected_domain_revision": 0,
            },
            "payload": {"title": "Restart persistence proof"},
            "observed_at": "2026-09-13T00:00:00Z",
        }
        with httpx.Client(base_url="http://api:8000", timeout=15) as client:
            if mode == "verify":
                # Check persisted state BEFORE sending an exact retry.
                with admin.connect() as connection:
                    for table in TABLES:
                        assert (
                            connection.execute(
                                text(
                                    f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"
                                ),
                                {"tenant": tenant},
                            ).scalar_one()
                            == 1
                        )
                    assert (
                        connection.execute(
                            text("SELECT state FROM platform.outbox WHERE tenant_id=:tenant"),
                            {"tenant": tenant},
                        ).scalar_one()
                        == "completed"
                    )
                receipt = client.get(f"/v1/receipts/{sys.argv[3]}", headers=headers)
                assert receipt.status_code == 200, receipt.text
                assert receipt.json()["receipt_id"] == sys.argv[3]
                assert receipt.json()["projection"]["status"] == "complete"
            response = client.post("/v1/canonical/mutations", json=body, headers=headers)
            assert response.status_code == (202 if mode == "prepare" else 200), response.text
            receipt_id = response.json()["receipt_id"]
            if mode == "verify":
                assert receipt_id == sys.argv[3]
                assert response.json()["duplicate"] is True
            # The running worker, not this probe, must assemble the accepted item.
            deadline = time.monotonic() + 20
            while True:
                progress_response = client.get(f"/v1/receipts/{receipt_id}", headers=headers)
                assert progress_response.status_code == 200, progress_response.text
                progress = progress_response.json()
                if progress["projection"]["status"] == "complete":
                    break
                if time.monotonic() >= deadline:
                    raise AssertionError("Live worker did not complete projection")
                time.sleep(0.2)
            assert progress["projection"]["revision"] == 1
            assert progress["indexing"]["status"] == "pending"
            print(
                json.dumps(
                    {
                        "phase": mode,
                        "tenant": tenant,
                        "receipt_id": receipt_id,
                        "status": "passed",
                        "duplicate": response.json()["duplicate"],
                        "projection_revision": progress["projection"]["revision"],
                    }
                )
            )
        if mode == "verify":
            with admin.begin() as connection:
                for table in (
                    "projection_transition",
                    *TABLES,
                    "ownership_scope",
                    "source_registration",
                    "tenant",
                ):
                    connection.execute(
                        text(f"DELETE FROM platform.{table} WHERE tenant_id=:tenant"),
                        {"tenant": tenant},
                    )
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
