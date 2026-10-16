"""Live restart/outage proof for durable fenced generation validation."""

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
from search_platform.indexing.document import index_name
from search_platform.indexing.generations import create
from search_platform.indexing.rebuild import claim as claim_rebuild
from search_platform.indexing.rebuild import process as process_rebuild
from search_platform.indexing.rebuild import request as request_rebuild
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.validation import claim as claim_validation
from search_platform.indexing.validation import process as process_validation
from search_platform.indexing.validation import request as request_validation
from search_platform.indexing.validation import retry as retry_validation
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import LeaseLost, claim_work, complete_work, read_snapshot
from search_platform.tenancy.authentication import verify_bearer


def _create(token: str, item: str) -> None:
    response = httpx.post(
        "http://api:8000/v1/canonical/mutations",
        headers={"Authorization": "Bearer " + token},
        json={
            "schema_version": "1.0",
            "event_id": "validation-create-" + item,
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
            "payload": {"title": "Validation " + item},
            "observed_at": "2026-09-20T00:00:00Z",
        },
        timeout=15,
    )
    assert response.status_code == 202, response.text


def _due(admin, tenant: str, table: str) -> None:
    with admin.begin() as connection:
        connection.execute(
            text(
                f"UPDATE platform.{table} SET next_attempt_at=clock_timestamp() "
                "WHERE tenant_id=:tenant"
            ),
            {"tenant": tenant},
        )


def _row(admin, tenant: str):
    return (
        admin.execute(
            text("""SELECT * FROM platform.generation_validation
              WHERE tenant_id=:tenant ORDER BY requested_at DESC LIMIT 1"""),
            {"tenant": tenant},
        )
        .mappings()
        .one()
    )


def _generation(admin, tenant: str) -> UUID:
    return UUID(str(_row(admin, tenant)["generation_id"]))


def _claims(admin, settings: Settings, tenant: str):
    with admin.connect() as connection:
        principal, version = connection.execute(
            text("""SELECT principal_id,credential_version FROM platform.source_registration
              WHERE tenant_id=:tenant AND source_id='source'"""),
            {"tenant": tenant},
        ).one()
    token = issue_token(settings, tenant, "source", principal, version)
    return token, verify_bearer("Bearer " + token, settings)


def _project(worker, tenant: str) -> None:
    while work := claim_work(worker, tenant, "validation-projection"):
        complete_work(worker, work, read_snapshot(worker, work))


def _catch_up(admin, worker, adapter, runtime, claims, tenant: str, generation: UUID) -> None:
    request_catchup(runtime, claims, generation)
    for _ in range(30):
        _due(admin, tenant, "generation_catchup")
        work = claim_catchup(worker, tenant, "validation-catchup")
        assert work is not None
        result = process_catchup(worker, work)
        while index := claim_index(worker, tenant, "validation-catchup-index"):
            assert process_index(worker, adapter, index)
        if result == "caught_up":
            return
    raise AssertionError("catch-up did not converge")


def _finish_validation(admin, worker, adapter, tenant: str) -> None:
    for _ in range(30):
        with admin.connect() as connection:
            row = _row(connection, tenant)
        if row["status"] == "validated":
            return
        assert row["status"] not in ("failed", "stale", "superseded"), row["last_error_code"]
        _due(admin, tenant, "generation_validation")
        work = claim_validation(worker, tenant, "validation-recovered")
        assert work is not None
        try:
            process_validation(worker, adapter, work)
        except EngineFailure as error:
            retry_validation(worker, work, error.code, terminal=error.terminal)
    raise AssertionError("validation did not complete")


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
            for item in ("a", "b", "c"):
                _create(token, item)
            _project(worker, tenant)
            generation = create(admin, tenant)
            prepare(worker, adapter, tenant, generation)
            request_rebuild(runtime, claims, generation)
            while True:
                _due(admin, tenant, "generation_rebuild")
                rebuild = claim_rebuild(worker, tenant, "validation-baseline")
                assert rebuild is not None
                result = process_rebuild(worker, rebuild)
                while index := claim_index(worker, tenant, "validation-baseline-index"):
                    assert process_index(worker, adapter, index)
                if result == "rebuilt":
                    break
            _catch_up(admin, worker, adapter, runtime, claims, tenant, generation)
            adapter.request("POST", f"/{index_name(generation)}/_refresh").raise_for_status()
            request_validation(runtime, claims, generation)
            with admin.begin() as connection:
                connection.execute(
                    text("""UPDATE platform.generation_validation SET batch_size=1
                      WHERE tenant_id=:tenant AND generation_id=:generation"""),
                    {"tenant": tenant, "generation": generation},
                )
            for _ in range(2):
                _due(admin, tenant, "generation_validation")
                work = claim_validation(worker, tenant, "validation-before-restart")
                assert work is not None and process_validation(worker, adapter, work) == "pending"
            with admin.connect() as connection:
                row = _row(connection, tenant)
                assert row["phase"] == "reconcile" and row["verified_documents"] == 1
            print("committed validation cursor before PostgreSQL restart")
        elif mode == "resume":
            _due(admin, tenant, "generation_validation")
            work = claim_validation(worker, tenant, "validation-after-restart")
            assert work is not None and process_validation(worker, adapter, work) == "pending"
            with admin.connect() as connection:
                row = _row(connection, tenant)
                assert row["verified_documents"] == 2
            print("PostgreSQL/worker restart resumed from the durable validation cursor")
        elif mode == "outage":
            _due(admin, tenant, "generation_validation")
            work = claim_validation(worker, tenant, "validation-outage")
            assert work is not None
            try:
                process_validation(worker, adapter, work)
            except EngineFailure as error:
                assert not error.terminal
                retry_validation(worker, work, error.code)
            else:
                raise AssertionError("validation ignored OpenSearch outage")
            with admin.connect() as connection:
                row = _row(connection, tenant)
                assert row["status"] == "retry_wait" and row["verified_documents"] == 2
            print("OpenSearch outage produced retry_wait without false progress")
        elif mode == "recovered":
            _finish_validation(admin, worker, adapter, tenant)
            with admin.connect() as connection:
                row = _row(connection, tenant)
                assert row["verified_documents"] == row["expected_documents"] == 3
            print("validation recovered and completed after OpenSearch returned")
        elif mode == "lease-before":
            token, claims = _claims(admin, settings, tenant)
            del token
            with admin.connect() as connection:
                generation = _generation(connection, tenant)
            with admin.begin() as connection:
                connection.execute(
                    text("""UPDATE platform.ownership_scope SET mutation_revision=mutation_revision+1
                      WHERE tenant_id=:tenant"""),
                    {"tenant": tenant},
                )
            _catch_up(admin, worker, adapter, runtime, claims, tenant, generation)
            reopened = request_validation(runtime, claims, generation)
            assert reopened.status == "pending" and reopened.duplicate
            _due(admin, tenant, "generation_validation")
            first = claim_validation(worker, tenant, "validation-reopened")
            assert first is not None and process_validation(worker, adapter, first) == "pending"
            stale = claim_validation(worker, tenant, "validation-owner-a", 1)
            assert stale is not None
            print(f"STALE_TOKEN={stale['lease_token']}")
        elif mode == "lease-after":
            time.sleep(1.2)
            with admin.connect() as connection:
                stale = dict(_row(connection, tenant))
            stale["lease_token"] = arguments[0]
            current = claim_validation(worker, tenant, "validation-owner-b")
            assert current is not None
            try:
                process_validation(worker, adapter, stale)
            except LeaseLost:
                pass
            else:
                raise AssertionError("stale validation owner committed after reclaim")
            assert process_validation(worker, adapter, current) == "pending"
            with admin.begin() as connection:
                connection.execute(
                    text("""UPDATE platform.ownership_scope SET mutation_revision=mutation_revision+1
                      WHERE tenant_id=:tenant"""),
                    {"tenant": tenant},
                )
            _due(admin, tenant, "generation_validation")
            final = claim_validation(worker, tenant, "validation-boundary-change")
            assert final is not None and process_validation(worker, adapter, final) == "stale"
            print("lease reclaim fenced the stale worker; boundary mutation prevented validation")
        elif mode == "final":
            with admin.connect() as connection:
                row = _row(connection, tenant)
                assert row["status"] == "stale" and row["phase"] == "done"
            print("durable validation restart/outage/lease/stale-boundary qualification passed")
        else:
            raise AssertionError(f"unknown mode: {mode}")
    finally:
        adapter.close()
        runtime.dispose()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
