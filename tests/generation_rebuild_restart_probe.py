"""Live PostgreSQL/indexer restart proof for durable generation-rebuild scan and drain."""

import os
import sys
import time
import httpx
from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.indexing.generations import activate, create, prepare
from search_platform.indexing.rebuild import claim, process, request
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import claim_work, complete_work, read_snapshot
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


def main() -> None:
    mode, tenant = sys.argv[1:]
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
        else:
            _wait(admin, tenant, "rebuilt")
            with admin.connect() as connection:
                row = _job(connection, tenant)
                assert row["phase"] == "done" and row["processed_count"] == 2
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.generation_rebuild_item WHERE tenant_id=:tenant"
                        ),
                        {"tenant": tenant},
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
