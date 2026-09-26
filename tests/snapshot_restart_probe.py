"""Live receiving/resume/ready snapshot persistence proof."""

import os
import sys

import httpx
from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.snapshot.service import manifest_digest


def token_for(admin, settings, tenant):
    with admin.connect() as connection:
        row = connection.execute(
            text("""SELECT principal_id,credential_version FROM platform.source_registration
            WHERE tenant_id=:tenant AND source_id='source'"""),
            {"tenant": tenant},
        ).one()
    return issue_token(settings, tenant, "source", row.principal_id, row.credential_version)


def call(method, path, token, payload=None):
    response = httpx.request(
        method,
        "http://api:8000" + path,
        json=payload,
        headers={"Authorization": "Bearer " + token},
        timeout=10,
    )
    assert response.status_code in (200, 202), response.text
    return response


def main() -> None:
    mode, tenant = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    items = [
        {"item_id": "a", "payload": {"title": "Alpha"}},
        {"item_id": "b", "payload": {"title": "Beta"}},
    ]
    try:
        if mode == "before":
            principal, version = provision(admin, tenant, "source")
            token = issue_token(settings, tenant, "source", principal, version)
            call(
                "POST",
                "/v1/snapshots",
                token,
                {
                    "schema_version": "1.0",
                    "snapshot_id": "restart-snapshot",
                    "scope_id": "items",
                    "authority_generation": 1,
                    "scope_epoch": 1,
                    "expected_mutation_revision": 0,
                },
            )
            call(
                "PUT",
                "/v1/snapshots/restart-snapshot/chunks/1",
                token,
                {"items": [items[1]]},
            )
            print("receiving snapshot and out-of-order chunk committed")
        elif mode == "resume":
            token = token_for(admin, settings, tenant)
            status = call("GET", "/v1/snapshots/restart-snapshot", token).json()
            assert status["status"] == "receiving" and status["received_chunk_count"] == 1
            call(
                "PUT",
                "/v1/snapshots/restart-snapshot/chunks/0",
                token,
                {"items": [items[0]]},
            )
            ready = call(
                "POST",
                "/v1/snapshots/restart-snapshot/complete",
                token,
                {
                    "expected_chunk_count": 2,
                    "expected_item_count": 2,
                    "manifest_hash": manifest_digest(items),
                },
            ).json()
            assert ready["status"] == "ready"
            print("snapshot resumed and completed after restart")
        else:
            token = token_for(admin, settings, tenant)
            ready = call("GET", "/v1/snapshots/restart-snapshot", token).json()
            assert ready["status"] == "ready" and ready["received_item_count"] == 2
            retry = call(
                "POST",
                "/v1/snapshots/restart-snapshot/complete",
                token,
                {
                    "expected_chunk_count": 2,
                    "expected_item_count": 2,
                    "manifest_hash": manifest_digest(items),
                },
            ).json()
            assert retry["duplicate"] is True
            print("ready snapshot and completion receipt survived second restart")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
