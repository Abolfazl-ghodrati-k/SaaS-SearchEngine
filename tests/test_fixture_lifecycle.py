"""Real dependency regressions for fixture ownership on exceptional paths."""

import gc
import os
import sqlite3
from uuid import uuid4

import generation_test_support
import httpx
import pytest
import test_acceptance
import test_indexing
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from test_acceptance import post
from test_acceptance import setup as setup
from test_projection import projection as projection
from test_reconciliation import cleanup_reconciliation

from search_platform.configuration.settings import Settings
from search_platform.connectors.unversioned_rest.store import Store
from search_platform.indexing.document import index_name, mapping
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.reconciliation.store import claim, evaluate, request_items


@pytest.mark.parametrize(
    "readiness",
    [
        "recovering",
        "missing",
        "partial",
        "terminal",
        "persistent",
        "health_timeout",
        "health_http_timeout",
    ],
)
@pytest.mark.parametrize("observer", ["legacy", "compiled"])
def test_fixture_requires_concrete_primary_readiness(projection, monkeypatch, readiness, observer):
    fixture = test_indexing.indexing.__wrapped__(projection)
    owned = next(fixture)
    try:
        generation = test_indexing.generation(owned)
        name = index_name(generation)
        original_request = owned["adapter"].request
        observations = []
        health_observations = []
        creates = []

        def recovering_primary(method, path, **kwargs):
            if method == "PUT" and path == "/" + name:
                creates.append(path)
            if method == "GET" and path == f"/_cluster/health/{name}":
                health_observations.append(path)
                assert kwargs["params"] == {
                    "wait_for_status": "yellow",
                    "wait_for_active_shards": "1",
                    "timeout": "2s",
                }
                if (
                    readiness in ("health_timeout", "health_http_timeout")
                    and len(health_observations) < 3
                ):
                    return httpx.Response(
                        408 if readiness == "health_http_timeout" else 200,
                        json={"status": "yellow", "timed_out": True, "active_primary_shards": 0},
                    )
            if method == "GET" and path == f"/{name}/_count":
                observations.append(path)
                if readiness not in ("health_timeout", "health_http_timeout") and (
                    len(observations) == 1 or readiness == "persistent"
                ):
                    status = {"missing": 404, "partial": 200, "terminal": 403}.get(readiness, 503)
                    return httpx.Response(
                        status,
                        json={"count": 0, "_shards": {"total": 1, "successful": 0, "failed": 1}},
                    )
            return original_request(method, path, **kwargs)

        def observe():
            if observer == "legacy":
                generation_test_support.prepare_legacy_fixture(
                    owned["worker"], owned["adapter"], owned["tenants"][0], generation
                )
            else:
                test_indexing.observe_fixture_index(
                    owned["adapter"], name, mapping(generation, "1.1")
                )

        with monkeypatch.context() as scoped:
            scoped.setattr(owned["adapter"], "request", recovering_primary)
            if readiness in ("terminal", "persistent"):
                expected = (
                    "GENERATION_INDEX_READINESS_FAILED"
                    if readiness == "terminal"
                    else "ENGINE_UNAVAILABLE"
                )
                with pytest.raises(EngineFailure, match=expected) as failure:
                    observe()
                assert failure.value.terminal is (readiness == "terminal")
                assert len(observations) == (1 if readiness == "terminal" else 3)
            else:
                observe()
                assert len(observations) == (
                    1 if readiness in ("health_timeout", "health_http_timeout") else 2
                )
                assert len(health_observations) == (
                    3 if readiness in ("health_timeout", "health_http_timeout") else 2
                )
            assert not creates
    finally:
        fixture.close()


@pytest.mark.parametrize("observer", ["legacy", "compiled"])
def test_metadata_retries_do_not_consume_primary_readiness_phase(projection, monkeypatch, observer):
    fixture = test_indexing.indexing.__wrapped__(projection)
    owned = next(fixture)
    try:
        generation = test_indexing.generation(owned)
        name = index_name(generation)
        original_request = owned["adapter"].request
        original_prepare = generation_test_support.prepare
        original_verify = owned["adapter"]._verify_uncertain_create
        metadata_attempts, reads, creates, backoff = [], [], [], []

        def delayed_metadata(*args, **kwargs):
            metadata_attempts.append(1)
            if len(metadata_attempts) < 3:
                raise EngineFailure("ENGINE_UNAVAILABLE")
            if observer == "legacy":
                return original_prepare(*args, **kwargs)
            return original_verify(*args, **kwargs)

        def delayed_primary(method, path, **kwargs):
            if method == "PUT" and path == "/" + name:
                creates.append(path)
            if method == "GET" and path == f"/{name}/_count":
                reads.append(path)
                if len(reads) < 3:
                    return httpx.Response(
                        503, json={"error": {"type": "no_shard_available_action_exception"}}
                    )
            return original_request(method, path, **kwargs)

        with monkeypatch.context() as scoped:
            scoped.setattr(owned["adapter"], "request", delayed_primary)
            scoped.setattr(generation_test_support.time, "sleep", backoff.append)
            if observer == "legacy":
                scoped.setattr(generation_test_support, "prepare", delayed_metadata)
                generation_test_support.prepare_legacy_fixture(
                    owned["worker"], owned["adapter"], owned["tenants"][0], generation
                )
            else:
                scoped.setattr(owned["adapter"], "_verify_uncertain_create", delayed_metadata)
                test_indexing.observe_fixture_index(
                    owned["adapter"], name, mapping(generation, "1.1")
                )
            assert len(metadata_attempts) == len(reads) == 3
            assert backoff == [1, 2, 1, 2]
            assert not creates
    finally:
        fixture.close()


def test_partial_tenant_setup_releases_rows_and_pools(monkeypatch):
    tenants = []
    engines = []
    original_provision = test_acceptance.provision
    original_create = test_acceptance.create_engine
    original_build = test_acceptance.build_engine

    def capture_create(*args, **kwargs):
        engine = original_create(*args, **kwargs)
        engines.append(engine)
        return engine

    def capture_build(*args, **kwargs):
        engine = original_build(*args, **kwargs)
        engines.append(engine)
        return engine

    def fail_provision(admin, tenant, source, **kwargs):
        tenants.append(tenant)
        original_provision(admin, tenant, source, **kwargs)
        raise RuntimeError("provision interrupted after commit")

    monkeypatch.setattr(test_acceptance, "create_engine", capture_create)
    monkeypatch.setattr(test_acceptance, "build_engine", capture_build)
    monkeypatch.setattr(test_acceptance, "provision", fail_provision)
    with pytest.raises(RuntimeError, match="provision interrupted"):
        next(test_acceptance.setup.__wrapped__())
    assert all(engine.pool.checkedout() == engine.pool.checkedin() == 0 for engine in engines)
    inspector = original_create(os.environ["TEST_ADMIN_URL"])
    try:
        with inspector.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM platform.tenant WHERE tenant_id=:tenant"),
                    {"tenant": tenants[0]},
                ).scalar_one()
                == 0
            )
    finally:
        inspector.dispose()


def test_tenant_cleanup_failure_still_disposes_engines(monkeypatch):
    original_cleanup = test_acceptance.cleanup_tenants
    fixture = test_acceptance.setup.__wrapped__()
    owned = next(fixture)

    def fail_cleanup(admin, tenants):
        raise RuntimeError("cleanup interrupted")

    # Registered cleanup is captured on entry; inject the database operation instead.
    original_begin = owned["admin"].begin
    monkeypatch.setattr(owned["admin"], "begin", lambda: fail_cleanup(None, None))
    try:
        with pytest.raises(RuntimeError, match="cleanup interrupted"):
            fixture.close()
        assert all(
            owned[key].pool.checkedout() == owned[key].pool.checkedin() == 0
            for key in ("admin", "runtime")
        )
    finally:
        monkeypatch.setattr(owned["admin"], "begin", original_begin)
        try:
            original_cleanup(owned["admin"], owned["tenants"])
        finally:
            owned["admin"].dispose()


def test_index_fixture_failed_readiness_closes_client(projection, monkeypatch):
    adapters = []
    original = test_indexing.OpenSearch

    def capture(settings):
        adapter = original(settings)
        adapters.append(adapter)
        return adapter

    def fail_ready(self):
        raise EngineFailure("INJECTED_READINESS_FAILURE")

    monkeypatch.setattr(test_indexing, "OpenSearch", capture)
    monkeypatch.setattr(OpenSearch, "ready", fail_ready)
    with pytest.raises(EngineFailure, match="INJECTED_READINESS_FAILURE"):
        next(test_indexing.indexing.__wrapped__(projection))
    assert len(adapters) == 1 and adapters[0].client.is_closed


def test_index_fixture_assertion_failure_cleans_partial_create(projection):
    fixture = test_indexing.indexing.__wrapped__(projection)
    owned = next(fixture)
    generation = test_indexing.create(owned["admin"], owned["tenants"][0])
    test_indexing.create_fixture_index(
        owned["adapter"], index_name(generation), mapping(generation)
    )
    # Index exists, but prepare/seeding and the fixture body never complete.
    with pytest.raises(AssertionError, match="body interrupted"):
        fixture.throw(AssertionError("body interrupted"))
    assert owned["adapter"].client.is_closed
    adapter = OpenSearch(Settings())
    try:
        assert adapter.request("HEAD", "/" + index_name(generation)).status_code == 404
        with owned["admin"].connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM platform.search_generation WHERE generation_id=:g"),
                    {"g": generation},
                ).scalar_one()
                == 0
            )
    finally:
        adapter.close()


def test_database_cleanup_failure_still_deletes_index_and_closes_client(projection, monkeypatch):
    fixture = test_indexing.indexing.__wrapped__(projection)
    owned = next(fixture)
    generation = test_indexing.generation(owned)
    original_cleanup = test_indexing.cleanup_generation_rows

    def fail_cleanup(projection):
        raise RuntimeError("database cleanup interrupted")

    monkeypatch.setattr(test_indexing, "cleanup_generation_rows", fail_cleanup)
    adapter = OpenSearch(Settings())
    try:
        with pytest.raises(RuntimeError, match="database cleanup interrupted"):
            fixture.close()
        assert owned["adapter"].client.is_closed
        assert adapter.request("HEAD", "/" + index_name(generation)).status_code == 404
    finally:
        try:
            original_cleanup(owned)
        finally:
            adapter.close()


def test_index_delete_failure_still_cleans_siblings_and_reports_error(monkeypatch):
    adapter = OpenSearch(Settings())
    generations = [uuid4() for _ in range(3)]
    original_request = adapter.request
    deletions = []
    try:
        for generation in generations:
            test_indexing.create_fixture_index(adapter, index_name(generation), mapping(generation))

        def lose_response(method, path, **kwargs):
            response = original_request(method, path, **kwargs)
            if method == "DELETE":
                deletions.append(path)
                if len(deletions) == 1:
                    raise EngineFailure("INJECTED_DELETE_RESPONSE_LOSS")
            return response

        monkeypatch.setattr(adapter, "request", lose_response)
        with pytest.raises(ExceptionGroup, match="Fixture index cleanup failed") as failure:
            test_indexing.delete_fixture_indexes(adapter, generations)
        assert len(failure.value.exceptions) == 1
        assert str(failure.value.exceptions[0]) == "INJECTED_DELETE_RESPONSE_LOSS"
        assert len(deletions) == 3
        assert all(
            original_request("HEAD", "/" + index_name(g)).status_code == 404 for g in generations
        )
    finally:
        monkeypatch.setattr(adapter, "request", original_request)
        try:
            test_indexing.delete_fixture_indexes(adapter, generations)
        finally:
            adapter.close()


@pytest.mark.parametrize("fail_migration", [False, True])
def test_migration_runner_disposes_pool_and_releases_lock(monkeypatch, fail_migration):
    engines = []
    original_create = create_engine

    def capture(*args, **kwargs):
        engine = original_create(*args, **kwargs)
        engines.append(engine)
        return engine

    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_ADMIN_URL"])
    monkeypatch.setattr("sqlalchemy.create_engine", capture)
    if fail_migration:
        from alembic.runtime.migration import MigrationContext

        def fail(self, **kwargs):
            raise RuntimeError("migration interrupted")

        monkeypatch.setattr(MigrationContext, "run_migrations", fail)
        with pytest.raises(RuntimeError, match="migration interrupted"):
            command.upgrade(config, "head")
    else:
        command.upgrade(config, "head")
    assert len(engines) == 1
    assert engines[0].pool.checkedout() == engines[0].pool.checkedin() == 0
    admin = original_create(os.environ["TEST_ADMIN_URL"])
    try:
        with admin.begin() as connection:
            assert connection.execute(text("SELECT pg_try_advisory_xact_lock(710001)")).scalar_one()
    finally:
        admin.dispose()


@pytest.mark.parametrize("interrupt", [False, True])
def test_connector_sqlite_connection_closes_without_gc(tmp_path, interrupt):
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        store = Store(tmp_path / "transport.sqlite")
        if interrupt:
            with pytest.raises(RuntimeError, match="transaction interrupted"):
                with store.connect() as connection:
                    connection.execute("INSERT INTO platform_cache VALUES ('t','i','{}')")
                    raise RuntimeError("transaction interrupted")
            with store.connect() as inspection:
                assert inspection.execute("SELECT count(*) FROM platform_cache").fetchone()[0] == 0
        else:
            with store.connect() as connection:
                connection.execute("SELECT 1").fetchone()
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connection.execute("SELECT 1")
    finally:
        if was_enabled:
            gc.enable()


def test_reconciliation_cleanup_preserves_other_fixture_work(projection):
    adapter = OpenSearch(Settings())
    try:
        for number, tenant in enumerate(projection["tenants"]):
            assert post(projection, token=projection["tokens"][number]).status_code == 202
            with projection["admin"].begin() as connection:
                # Simulate missing scheduling work before any worker claims it.
                # Reconciliation must create a new, repair-linked outbox row.
                connection.execute(
                    text("DELETE FROM platform.outbox WHERE tenant_id=:tenant"),
                    {"tenant": tenant},
                )
            assert request_items(projection["worker"], tenant, "source", ["same-item"]) == 1
            work = claim(projection["worker"], tenant, "lifecycle-reconciliation")
            assert work is not None and evaluate(projection["worker"], adapter, work)
        with projection["admin"].connect() as connection:
            for tenant in projection["tenants"]:
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.outbox "
                            "WHERE tenant_id=:tenant AND reconciliation_id IS NOT NULL"
                        ),
                        {"tenant": tenant},
                    ).scalar_one()
                    == 1
                )
        cleanup_reconciliation(
            {**projection, "tenants": [projection["tenants"][0], "unused-" + uuid4().hex]}
        )
        with projection["admin"].connect() as connection:
            for number, tenant in enumerate(projection["tenants"]):
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.outbox "
                            "WHERE tenant_id=:tenant AND reconciliation_id IS NOT NULL"
                        ),
                        {"tenant": tenant},
                    ).scalar_one()
                    == number
                )
    finally:
        try:
            cleanup_reconciliation(projection)
        finally:
            adapter.close()
