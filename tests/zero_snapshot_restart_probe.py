"""Live restart proof for bounded zero-item snapshot absence reconciliation."""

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


def mutation(item_id, event_id, scope_epoch):
    return {
        "schema_version": "1.0",
        "event_id": event_id,
        "source_id": "source",
        "entity": {"type": "item", "id": item_id},
        "domain": "metadata",
        "operation": "create",
        "authority_generation": 1,
        "scope_epoch": scope_epoch,
        "ordering": {
            "mode": "platform_cas",
            "expected_head_revision": 0,
            "expected_domain_revision": 0,
        },
        "payload": {"title": item_id},
        "observed_at": "2026-09-26T00:00:00Z",
    }


def create_empty(token, snapshot_id, checkpoint):
    call(
        "POST",
        "/v1/snapshots",
        token,
        {
            "schema_version": "1.0",
            "snapshot_id": snapshot_id,
            "scope_id": "items",
            "authority_generation": checkpoint["authority_generation"],
            "scope_epoch": checkpoint["scope_epoch"],
            "expected_mutation_revision": checkpoint["mutation_revision"],
        },
    )
    return call(
        "POST",
        f"/v1/snapshots/{snapshot_id}/complete",
        token,
        {
            "expected_chunk_count": 0,
            "expected_item_count": 0,
            "manifest_hash": manifest_digest([]),
        },
    )


def main() -> None:
    mode, tenant = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    worker = create_engine(os.environ["TEST_WORKER_URL"])
    try:
        token = credentials(admin, settings, tenant, mode == "before")
        if mode == "before":
            for number in range(3):
                call(
                    "POST",
                    "/v1/canonical/mutations",
                    token,
                    mutation(f"absent-{number}", f"create-{number}", 1),
                )
            checkpoint = call("GET", "/v1/canonical/scopes/items/checkpoint", token)
            completed = create_empty(token, "empty-restart", checkpoint)
            assert completed["status"] == "ready" and completed["chunks"] == []
            call("POST", "/v1/snapshots/empty-restart/apply", token)
            with admin.begin() as connection:
                connection.execute(
                    text("UPDATE platform.snapshot_apply SET batch_size=1 WHERE tenant_id=:tenant"),
                    {"tenant": tenant},
                )
            phase = claim_apply(worker, tenant, "zero-before-phase", 30)
            assert phase is not None and process_batch(worker, phase) == "pending"
            first = claim_apply(worker, tenant, "zero-before-delete", 30)
            assert first is not None and process_batch(worker, first) == "pending"
            status = call("GET", "/v1/snapshots/empty-restart/apply", token)
            assert status["phase"] == "deletes" and status["deleted_count"] == 1
            print("empty snapshot completion and first bounded absence batch committed")
        elif mode == "resume":
            while (claim := claim_apply(worker, tenant, "zero-resume", 30)) is not None:
                process_batch(worker, claim)
            status = call("GET", "/v1/snapshots/empty-restart/apply", token)
            assert status["status"] == "applied" and status["deleted_count"] == 3
            duplicate = call("POST", "/v1/snapshots/empty-restart/apply", token)
            assert duplicate["duplicate"] is True and duplicate["deleted_count"] == 3
            with admin.connect() as connection:
                assert (
                    connection.execute(
                        text("""SELECT count(*) FROM platform.canonical_item
                    WHERE tenant_id=:tenant AND lifecycle='tombstoned'"""),
                        {"tenant": tenant},
                    ).scalar_one()
                    == 3
                )
            checkpoint = call("GET", "/v1/canonical/scopes/items/checkpoint", token)
            completed = create_empty(token, "stale-empty-after-restart", checkpoint)
            assert completed["status"] == "ready"
            print("bounded empty apply resumed; second empty completion persisted")
        else:
            checkpoint = call("GET", "/v1/canonical/scopes/items/checkpoint", token)
            call(
                "POST",
                "/v1/canonical/mutations",
                token,
                mutation(
                    "new-after-observation", "new-after-observation", checkpoint["scope_epoch"]
                ),
            )
            stale = call("POST", "/v1/snapshots/stale-empty-after-restart/apply", token)
            assert stale["status"] == "superseded"
            assert stale["failure_reason"] == "mutation_revision_changed"
            current = call("GET", "/v1/canonical/entities/item/new-after-observation", token)
            assert current["lifecycle"] == "unpublished"
            print("stale empty observation remained fenced after the second restart")
    finally:
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
