"""Live PostgreSQL/indexer restart proof for durable generation-rebuild scan and drain."""

import os
import sys
import time

import httpx
from generation_test_support import activate_legacy_fixture as activate
from generation_test_support import prepare_legacy_fixture as prepare
from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.indexing.generations import create
from search_platform.indexing.rebuild import claim, process, request
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import LeaseLost, claim_work, complete_work, read_snapshot
from search_platform.tenancy.authentication import verify_bearer


def _call(token: str, item: str) -> None:
    response = httpx.post(
        "http://api:8000/v1/canonical/mutations",
        headers={"Authorization": "Bearer " + token},
        json={
            "schema_version": "1.0",
            "event_id": "rebuild-" + item,
            "source_id": "source",
            "entity": {"type": "item", "id": item},
            "domain": "metadata",
            "operation": "create",
            "authority_generation": 1,
            "scope_epoch": 1,
            "ordering": {
                "mode": "platform_cas",
                "expected_head_revision": 0,
                "expected_domain_revision": 0,
            },
            "payload": {"title": "Restart " + item},
            "observed_at": "2026-09-19T00:00:00Z",
        },
        timeout=15,
    )
    assert response.status_code == 202, response.text


def _job(admin, tenant: str):
    return (
        admin.execute(
            text("""SELECT * FROM platform.generation_rebuild
      WHERE tenant_id=:tenant ORDER BY requested_at DESC LIMIT 1"""),
            {"tenant": tenant},
        )
        .mappings()
        .one()
    )


def _wait(admin, tenant: str, status: str, timeout: float = 25) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with admin.connect() as connection:
            row = _job(connection, tenant)
        if row["status"] == status:
            return
        assert row["status"] not in ("failed", "superseded"), row["last_error_code"]
        time.sleep(0.2)
    raise AssertionError(f"rebuild did not reach {status}")


def _generation(admin, tenant: str):
    return admin.execute(
        text(
            "SELECT generation_id FROM platform.generation_rebuild WHERE tenant_id=:tenant "
            "ORDER BY requested_at DESC LIMIT 1"
        ),
        {"tenant": tenant},
    ).scalar_one()


def main() -> None:
    mode, tenant, *arguments = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    runtime = create_engine(os.environ["DATABASE_URL"])
    worker = create_engine(os.environ["TEST_WORKER_URL"])
    adapter = OpenSearch(settings)
    try:
        if mode == "scan-before":
            principal, version = provision(admin, tenant, "source")
            token = issue_token(settings, tenant, "source", principal, version)
            claims = verify_bearer("Bearer " + token, settings)
            for item in ("a", "b"):
                _call(token, item)
            while (projection := claim_work(worker, tenant, "rebuild-probe")) is not None:
                complete_work(worker, projection, read_snapshot(worker, projection))
            generation = create(admin, tenant)
            prepare(worker, adapter, tenant, generation)
            request(runtime, claims, generation)
            with admin.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE platform.generation_rebuild SET batch_size=1 WHERE tenant_id=:tenant"
                    ),
                    {"tenant": tenant},
                )
            work = claim(worker, tenant, "scan-before")
            assert work is not None and process(worker, work) == "pending"
            with admin.connect() as connection:
                row = _job(connection, tenant)
                assert row["phase"] == "scan" and row["cursor_item_id"] == "a"
                assert row["processed_count"] == 1
            try:
                activate(admin, tenant, generation)
            except ValueError:
                pass
            else:
                raise AssertionError("activation unexpectedly enabled")
            print("committed scan cursor and activation block verified")
        elif mode == "scan-after":
            with admin.connect() as connection:
                before = _job(connection, tenant)
                assert before["phase"] == "scan" and before["cursor_item_id"] == "a"
            while (work := claim(worker, tenant, "scan-after")) is not None:
                assert process(worker, work) in ("pending", "rebuilt")
                with admin.connect() as connection:
                    if _job(connection, tenant)["phase"] == "drain":
                        break
            with admin.connect() as connection:
                row = _job(connection, tenant)
                requirements = connection.execute(
                    text(
                        "SELECT count(*) FROM platform.generation_rebuild_item WHERE tenant_id=:tenant"
                    ),
                    {"tenant": tenant},
                ).scalar_one()
                assert (
                    row["phase"] == "drain" and row["cursor_item_id"] == "b" and requirements == 2
                )
                assert row["status"] != "rebuilt"
            print("PostgreSQL restart resumed durable scan cursor into durable drain")
        elif mode == "drain-before":
            with admin.connect() as connection:
                row = _job(connection, tenant)
                assert row["phase"] == "drain" and row["status"] != "rebuilt"
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.generation_rebuild_item WHERE tenant_id=:tenant"
                        ),
                        {"tenant": tenant},
                    ).scalar_one()
                    == 2
                )
            print("drain requirements remain outstanding before indexer restart")
        elif mode == "outage":
            with admin.connect() as connection:
                row = _job(connection, tenant)
                generation = _generation(connection, tenant)
                assert row["phase"] == "drain" and row["status"] != "rebuilt"
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.generation_rebuild_item WHERE tenant_id=:tenant"
                        ),
                        {"tenant": tenant},
                    ).scalar_one()
                    == 2
                )
            work = claim_index(worker, tenant, "outage-owner", 1)
            assert work is not None and not process_index(worker, adapter, work)
            with admin.connect() as connection:
                row = _job(connection, tenant)
                progress = connection.execute(
                    text(
                        "SELECT count(*) FROM platform.index_progress WHERE tenant_id=:tenant "
                        "AND generation_id=:generation"
                    ),
                    {"tenant": tenant, "generation": generation},
                ).scalar_one()
                retrying = connection.execute(
                    text(
                        "SELECT count(*) FROM platform.index_work WHERE tenant_id=:tenant "
                        "AND generation_id=:generation AND state='retry_wait'"
                    ),
                    {"tenant": tenant, "generation": generation},
                ).scalar_one()
                assert row["phase"] == "drain" and row["status"] != "rebuilt"
                assert progress == 0 and retrying >= 1
            try:
                activate(admin, tenant, generation)
            except ValueError:
                pass
            else:
                raise AssertionError("activation unexpectedly enabled during outage")
            print(
                "OpenSearch outage retained drain requirements and retryable work without progress"
            )
        elif mode == "outage-after":
            _wait(admin, tenant, "rebuilt")
            with admin.connect() as connection:
                generation = _generation(connection, tenant)
                row = _job(connection, tenant)
                progress = connection.execute(
                    text(
                        "SELECT count(*) FROM platform.index_progress WHERE tenant_id=:tenant "
                        "AND generation_id=:generation"
                    ),
                    {"tenant": tenant, "generation": generation},
                ).scalar_one()
                assert row["phase"] == "done" and progress == 2
            assert adapter.get(generation, tenant, "a") is not None
            print("OpenSearch recovery completed target work and then rebuilt")
        elif mode == "lease-before":
            generation = create(admin, tenant)
            prepare(worker, adapter, tenant, generation)
            with admin.connect() as connection:
                principal, version = connection.execute(
                    text(
                        "SELECT principal_id,credential_version FROM platform.source_registration "
                        "WHERE tenant_id=:tenant AND source_id='source'"
                    ),
                    {"tenant": tenant},
                ).one()
            claims = verify_bearer(
                "Bearer " + issue_token(settings, tenant, "source", principal, version), settings
            )
            request(runtime, claims, generation)
            with admin.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE platform.generation_rebuild SET batch_size=1 WHERE "
                        "tenant_id=:tenant AND generation_id=:generation"
                    ),
                    {"tenant": tenant, "generation": generation},
                )
            first = claim(worker, tenant, "lease-owner-a", 1)
            assert first is not None and process(worker, first) == "pending"
            stale = claim(worker, tenant, "lease-owner-a", 1)
            assert stale is not None
            print(f"STALE_TOKEN={stale['lease_token']}")
        elif mode == "lease-after":
            time.sleep(1.2)
            stale_token = arguments[0]
            with admin.connect() as connection:
                job = _job(connection, tenant)
            stale = dict(job)
            stale["lease_token"] = stale_token
            current = claim(worker, tenant, "lease-owner-b", 30)
            assert current is not None
            try:
                process(worker, stale)
            except LeaseLost:
                pass
            else:
                raise AssertionError("stale rebuild owner committed after reclaim")
            assert process(worker, current) in ("pending", "rebuilt")
            print("owner B reclaimed expired lease; stale token was fenced")
        else:
            _wait(admin, tenant, "rebuilt")
            with admin.connect() as connection:
                row = _job(connection, tenant)
                assert row["phase"] == "done" and row["processed_count"] == 2
                generation = row["generation_id"]
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.generation_rebuild_item "
                            "WHERE tenant_id=:tenant AND generation_id=:generation"
                        ),
                        {"tenant": tenant, "generation": generation},
                    ).scalar_one()
                    == 2
                )
            print("restarted indexer resumed drain and proved rebuilt only after progress")
    finally:
        adapter.close()
        runtime.dispose()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
