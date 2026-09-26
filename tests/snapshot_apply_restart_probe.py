"""Live durable snapshot apply checkpoint/restart proof."""

import os
import sys

import httpx
from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.snapshot.apply import claim_apply, process_batch
from search_platform.snapshot.service import manifest_digest


def call(method, path, token, payload=None):
    response = httpx.request(
        method,
        "http://api:8000" + path,
        json=payload,
        headers={"Authorization": "Bearer " + token},
        timeout=10,
    )
    assert response.status_code in (200, 202), response.text
    return response.json()


def credentials(admin, settings, tenant, create=False):
    if create:
        principal, version = provision(admin, tenant, "source")
    else:
        with admin.connect() as connection:
            principal, version = connection.execute(
                text("""SELECT principal_id,credential_version FROM platform.source_registration
                WHERE tenant_id=:tenant AND source_id='source'"""),
                {"tenant": tenant},
            ).one()
    return issue_token(settings, tenant, "source", principal, version)


def main() -> None:
    mode, tenant = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    worker = create_engine(os.environ["TEST_WORKER_URL"])
    items = [
        {"item_id": "a", "payload": {"title": "Alpha"}},
        {"item_id": "b", "payload": {"title": "Beta"}},
    ]
    try:
        token = credentials(admin, settings, tenant, mode == "before")
        if mode == "before":
            call(
                "POST",
                "/v1/snapshots",
                token,
                {
                    "schema_version": "1.0",
                    "snapshot_id": "apply-restart",
                    "scope_id": "items",
                    "authority_generation": 1,
                    "scope_epoch": 1,
                    "expected_mutation_revision": 0,
                },
            )
            call("PUT", "/v1/snapshots/apply-restart/chunks/0", token, {"items": items})
            call(
                "POST",
                "/v1/snapshots/apply-restart/complete",
                token,
                {
                    "expected_chunk_count": 1,
                    "expected_item_count": 2,
                    "manifest_hash": manifest_digest(items),
                },
            )
            call("POST", "/v1/snapshots/apply-restart/apply", token)
            with admin.begin() as connection:
                connection.execute(
                    text("UPDATE platform.snapshot_apply SET batch_size=1 WHERE tenant_id=:tenant"),
                    {"tenant": tenant},
                )
            claim = claim_apply(worker, tenant, "restart-before", 30)
            assert claim is not None and process_batch(worker, claim) == "pending"
            status = call("GET", "/v1/snapshots/apply-restart/apply", token)
            assert status["created_count"] == 1 and status["cursor_item_id"] == "a"
            print("first apply batch and checkpoint committed")
        elif mode == "resume":
            while (claim := claim_apply(worker, tenant, "restart-resume", 30)) is not None:
                process_batch(worker, claim)
            status = call("GET", "/v1/snapshots/apply-restart/apply", token)
            assert status["status"] == "applied" and status["created_count"] == 2
            checkpoint = call("GET", "/v1/canonical/scopes/items/checkpoint", token)
            stale_items = [{"item_id": "a", "payload": {"title": "Stale Alpha"}}]
            call(
                "POST",
                "/v1/snapshots",
                token,
                {
                    "schema_version": "1.0",
                    "snapshot_id": "stale-after-restart",
                    "scope_id": "items",
                    "authority_generation": checkpoint["authority_generation"],
                    "scope_epoch": checkpoint["scope_epoch"],
                    "expected_mutation_revision": checkpoint["mutation_revision"],
                },
            )
            call(
                "PUT",
                "/v1/snapshots/stale-after-restart/chunks/0",
                token,
                {"items": stale_items},
            )
            call(
                "POST",
                "/v1/snapshots/stale-after-restart/complete",
                token,
                {
                    "expected_chunk_count": 1,
                    "expected_item_count": 1,
                    "manifest_hash": manifest_digest(stale_items),
                },
            )
            print("snapshot apply resumed; stale observation persisted for restart proof")
        else:
            status = call("GET", "/v1/snapshots/apply-restart/apply", token)
            assert status["status"] == "applied" and status["created_count"] == 2
            duplicate = call("POST", "/v1/snapshots/apply-restart/apply", token)
            assert duplicate["duplicate"] is True
            entity = call("GET", "/v1/canonical/entities/item/a", token)
            replacement = call(
                "POST",
                "/v1/canonical/mutations",
                token,
                {
                    "schema_version": "1.0",
                    "event_id": "newer-after-snapshot-restart",
                    "source_id": "source",
                    "entity": {"type": "item", "id": "a"},
                    "domain": "metadata",
                    "operation": "replace",
                    "incarnation": entity["entity"]["incarnation"],
                    "authority_generation": entity["scope"]["authority_generation"],
                    "scope_epoch": entity["scope"]["scope_epoch"],
                    "ordering": {
                        "mode": "platform_cas",
                        "expected_head_revision": entity["head_revision"],
                        "expected_domain_revision": entity["domains"][0]["revision"],
                    },
                    "payload": {"title": "Newer after restart"},
                    "observed_at": "2026-09-26T00:00:00Z",
                },
            )
            assert replacement["duplicate"] is False
            stale = call("POST", "/v1/snapshots/stale-after-restart/apply", token)
            assert stale["status"] == "superseded"
            assert stale["failure_reason"] == "mutation_revision_changed"
            current = call("GET", "/v1/canonical/entities/item/a", token)
            assert current["domains"][0]["payload"] == {"title": "Newer after restart"}
            with admin.connect() as connection:
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:tenant"
                        ),
                        {"tenant": tenant},
                    ).scalar_one()
                    == 2
                )
            print("exact retry and stale-observation rejection survived second restart")
    finally:
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
