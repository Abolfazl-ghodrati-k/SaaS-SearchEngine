"""Live restart/outage proof for durable generation catch-up scan and drain."""

import os
import sys
import time
from uuid import UUID

import httpx
from generation_test_support import prepare_legacy_fixture as prepare
from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.indexing.catchup import claim as claim_catchup
from search_platform.indexing.catchup import process as process_catchup
from search_platform.indexing.catchup import request as request_catchup
from search_platform.indexing.generations import create
from search_platform.indexing.rebuild import claim as claim_rebuild
from search_platform.indexing.rebuild import process as process_rebuild
from search_platform.indexing.rebuild import request as request_rebuild
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import (
    LeaseLost,
    claim_work,
    complete_work,
    read_snapshot,
)
from search_platform.tenancy.authentication import verify_bearer


def _mutation(
    token: str, item: str, event: str, *, create_item: bool, incarnation: str | None = None
) -> None:
    operation = "create" if create_item else "patch"
    expected = 0 if create_item else 1
    body = {
        "schema_version": "1.0",
        "event_id": event,
        "source_id": "source",
        "entity": {"type": "item", "id": item},
        "domain": "metadata",
        "operation": operation,
        "authority_generation": 1,
        "scope_epoch": 1,
        "ordering": {
            "mode": "platform_cas",
            "expected_head_revision": expected,
            "expected_domain_revision": expected,
        },
        "payload": {"title": f"Catch-up {event}"},
        "observed_at": "2026-09-20T00:00:00Z",
    }
    if operation == "patch":
        assert incarnation is not None
        body["incarnation"] = incarnation
        body["field_mask"] = ["title"]
        response = httpx.post(
            "http://api:8000/v1/canonical/mutations",
            headers={"Authorization": "Bearer " + token},
            json=body,
            timeout=15,
        )
        assert response.status_code == 202, response.text
        return
    response = httpx.post(
        "http://api:8000/v1/canonical/mutations",
        headers={"Authorization": "Bearer " + token},
        json=body,
        timeout=15,
    )
    assert response.status_code == 202, response.text


def _project_all(worker, tenant: str) -> None:
    while work := claim_work(worker, tenant, "catchup-restart-projection"):
        complete_work(worker, work, read_snapshot(worker, work))


def _row(admin, tenant: str):
    return (
        admin.execute(
            text("""SELECT * FROM platform.generation_catchup
              WHERE tenant_id=:tenant ORDER BY requested_at DESC LIMIT 1"""),
            {"tenant": tenant},
        )
        .mappings()
        .one()
    )


def _generation(admin, tenant: str) -> UUID:
    return UUID(str(_row(admin, tenant)["generation_id"]))


def _due(admin, tenant: str, table: str) -> None:
    with admin.begin() as connection:
        connection.execute(
            text(
                f"UPDATE platform.{table} SET next_attempt_at=clock_timestamp() "
                "WHERE tenant_id=:tenant"
            ),
            {"tenant": tenant},
        )


def _wait_caught_up(admin, tenant: str, timeout: float = 45) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with admin.connect() as connection:
            row = _row(connection, tenant)
        if row["status"] == "caught_up":
            return
        assert row["status"] not in ("failed", "superseded"), row["last_error_code"]
        time.sleep(0.25)
    raise AssertionError("catch-up did not converge after recovery")


def main() -> None:
    mode, tenant, *arguments = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    runtime = create_engine(os.environ["DATABASE_URL"])
    worker = create_engine(os.environ["TEST_WORKER_URL"])
    adapter = OpenSearch(settings)
    try:
        if mode == "prepare":
            principal, version = provision(admin, tenant, "source")
            token = issue_token(settings, tenant, "source", principal, version)
            claims = verify_bearer("Bearer " + token, settings)
            for item in ("a", "b"):
                _mutation(token, item, f"create-{item}", create_item=True)
            _project_all(worker, tenant)
            generation = create(admin, tenant)
            prepare(worker, adapter, tenant, generation)
            request_rebuild(runtime, claims, generation)
            while True:
                _due(admin, tenant, "generation_rebuild")
                rebuild = claim_rebuild(worker, tenant, "catchup-baseline")
                assert rebuild is not None
                result = process_rebuild(worker, rebuild)
                while index := claim_index(worker, tenant, "catchup-baseline-index"):
                    assert process_index(worker, adapter, index)
                if result == "rebuilt":
                    break
            with admin.connect() as connection:
                incarnation = str(
                    connection.execute(
                        text("""SELECT incarnation FROM platform.canonical_item
                          WHERE tenant_id=:tenant AND item_id='a'"""),
                        {"tenant": tenant},
                    ).scalar_one()
                )
            _mutation(
                token,
                "a",
                "after-baseline-a",
                create_item=False,
                incarnation=incarnation,
            )
            _project_all(worker, tenant)
            request_catchup(runtime, claims, generation)
            with admin.begin() as connection:
                connection.execute(
                    text("""UPDATE platform.generation_catchup SET batch_size=1
                      WHERE tenant_id=:tenant AND generation_id=:generation"""),
                    {"tenant": tenant, "generation": generation},
                )
            first = claim_catchup(worker, tenant, "scan-before")
            assert first is not None and process_catchup(worker, first) == "pending"
            _due(admin, tenant, "generation_catchup")
            second = claim_catchup(worker, tenant, "scan-before")
            assert second is not None and process_catchup(worker, second) == "pending"
            with admin.connect() as connection:
                row = _row(connection, tenant)
                assert row["phase"] == "scan" and row["cursor_item_id"] == "a"
            print("committed catch-up scan cursor before PostgreSQL restart")
        elif mode == "resume-drain":
            for _ in range(2):
                _due(admin, tenant, "generation_catchup")
                work = claim_catchup(worker, tenant, "scan-after")
                assert work is not None and process_catchup(worker, work) == "pending"
            with admin.connect() as connection:
                row = _row(connection, tenant)
                assert row["phase"] == "drain" and row["cursor_item_id"] == ""
                assert row["processed_count"] == 2 and row["status"] != "caught_up"
            print("PostgreSQL restart resumed the durable cursor into drain")
        elif mode == "outage":
            with admin.connect() as connection:
                generation = _generation(connection, tenant)
            index = claim_index(worker, tenant, "catchup-outage", 1)
            assert index is not None and not process_index(worker, adapter, index)
            _due(admin, tenant, "generation_catchup")
            catchup = claim_catchup(worker, tenant, "catchup-outage")
            assert catchup is not None and process_catchup(worker, catchup) == "pending"
            with admin.connect() as connection:
                row = _row(connection, tenant)
                progress = connection.execute(
                    text("""SELECT projection_revision FROM platform.index_progress
                      WHERE tenant_id=:tenant AND generation_id=:generation AND item_id='a'"""),
                    {"tenant": tenant, "generation": generation},
                ).scalar_one()
                assert row["phase"] == "drain" and progress == 1
            print("OpenSearch outage retained unsatisfied catch-up drain evidence")
        elif mode == "recovered":
            _wait_caught_up(admin, tenant)
            with admin.connect() as connection:
                generation = _generation(connection, tenant)
            stored = adapter.get(generation, tenant, "a")
            assert stored is not None and stored["_source"]["projection_revision"] == 2
            print("indexer/OpenSearch recovery converged catch-up after drain restart")
        elif mode == "lease-before":
            with admin.connect() as connection:
                principal, version = connection.execute(
                    text("""SELECT principal_id,credential_version
                      FROM platform.source_registration
                      WHERE tenant_id=:tenant AND source_id='source'"""),
                    {"tenant": tenant},
                ).one()
                generation = _generation(connection, tenant)
            token = issue_token(settings, tenant, "source", principal, version)
            claims = verify_bearer("Bearer " + token, settings)
            with admin.connect() as connection:
                incarnation = str(
                    connection.execute(
                        text("""SELECT incarnation FROM platform.canonical_item
                          WHERE tenant_id=:tenant AND item_id='b'"""),
                        {"tenant": tenant},
                    ).scalar_one()
                )
            _mutation(
                token,
                "b",
                "after-caught-b",
                create_item=False,
                incarnation=incarnation,
            )
            _project_all(worker, tenant)
            reopened = request_catchup(runtime, claims, generation)
            assert reopened.status == "pending" and reopened.duplicate
            work = claim_catchup(worker, tenant, "lease-setup")
            assert work is not None and process_catchup(worker, work) == "pending"
            stale = claim_catchup(worker, tenant, "lease-owner-a", 1)
            assert stale is not None
            print(f"STALE_TOKEN={stale['lease_token']}")
        elif mode == "lease-after":
            time.sleep(1.2)
            with admin.connect() as connection:
                stale = dict(_row(connection, tenant))
            stale["lease_token"] = arguments[0]
            current = claim_catchup(worker, tenant, "lease-owner-b", 30)
            assert current is not None
            try:
                process_catchup(worker, stale)
            except LeaseLost:
                pass
            else:
                raise AssertionError("stale catch-up owner committed after reclaim")
            assert process_catchup(worker, current) == "pending"
            print("expired catch-up lease was reclaimed and the stale owner was fenced")
        elif mode == "final":
            _wait_caught_up(admin, tenant)
            with admin.connect() as connection:
                row = _row(connection, tenant)
                assert row["phase"] == "done" and row["pass_count"] >= 2
            print("durable catch-up reconverged after restart, outage, and lease reclaim")
        else:
            raise AssertionError(f"unknown mode: {mode}")
    finally:
        adapter.close()
        runtime.dispose()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
