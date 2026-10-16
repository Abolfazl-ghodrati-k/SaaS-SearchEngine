"""Queued searches preserve pool cleanup capacity, tenant fences and deadlines."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Event

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup

from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.performance import measuring
from search_platform.search import scheduling
from search_platform.search.admission import budget, execution_deadline, remaining_seconds
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def claims(fixture, index=0):
    return verify_bearer("Bearer " + fixture["tokens"][index], fixture["settings"])


def wait_for(predicate):
    until = time.monotonic() + 3
    while not predicate():
        assert time.monotonic() < until, (
            "Concurrent operation did not reach its synchronization point"
        )
        time.sleep(0.005)


def waiting(engine):
    scheduler = scheduling._schedulers[engine]
    with scheduler.condition:
        return len(scheduler.waiters)


def test_waiting_search_does_not_take_cleanup_pool_slot(setup):
    f = setup
    engine, settings = f["runtime"], f["settings"]
    principals = [claims(f, i) for i in (0, 1)]
    entered, release = Event(), Event()

    def queued():
        with execution_deadline(10), measuring(True) as phases:
            with scheduling.serving_slot(engine, principals[0], settings, building=True):
                with engine.connect() as c:
                    assert c.execute(text("SELECT 1")).scalar_one() == 1
                    entered.set()
                    assert release.wait(3)
        return phases

    held = [ExitStack() for _ in range(4)]
    try:
        for i, stack in enumerate(held):
            stack.enter_context(
                scheduling.serving_slot(engine, principals[i // 2], settings, building=True)
            )
            stack.enter_context(engine.connect())
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(queued)
            try:
                wait_for(lambda: waiting(engine) == 1)
                assert engine.pool.checkedout() == 4
                # The fifth real connection remains usable for authenticated
                # release/cleanup even while all serving slots are occupied.
                with authenticated_transaction(engine, principals[0], compact=True) as (c, _):
                    assert c.execute(text("SELECT 1")).scalar_one() == 1
                assert not entered.is_set()
                held[0].close()
                assert entered.wait(3)
            finally:
                release.set()
                for stack in held:
                    stack.close()
            phases = future.result(timeout=3)
        assert phases["serving_capacity"] == 4
        assert phases["serving_queue_wait_ms"] > 0
        assert engine.pool.checkedout() == 0 and engine.pool.overflow() <= 0
    finally:
        release.set()
        for stack in held:
            stack.close()


def test_busy_source_does_not_block_another_tenant_and_waiter_is_bounded(setup, monkeypatch):
    f = setup
    engine = f["runtime"]
    settings = f["settings"].model_copy(update={"search_build_concurrency": 1})
    first, other = claims(f), claims(f, 1)
    monkeypatch.setattr(scheduling, "MAX_WAITERS", 1)

    def same_source():
        with execution_deadline(0.3):
            with scheduling.serving_slot(engine, first, settings, building=True):
                pytest.fail("The active source must retain its sole build slot")

    with scheduling.serving_slot(engine, first, settings, building=True):
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(same_source)
            wait_for(lambda: waiting(engine) == 1)
            with pytest.raises(AcceptanceError) as full:
                with scheduling.serving_slot(engine, other, settings, building=True):
                    pytest.fail("Waiting capacity must remain bounded")
            assert full.value.error.code == "SEARCH_RATE_OR_CONCURRENCY_LIMIT"
            monkeypatch.setattr(scheduling, "MAX_WAITERS", 2)
            with scheduling.serving_slot(engine, other, settings, building=True):
                with authenticated_transaction(engine, other, compact=True) as (c, _):
                    assert (
                        c.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one()
                        == other.tenant_id
                    )
            with pytest.raises(AcceptanceError) as expired:
                future.result(timeout=3)
            assert expired.value.error.code == "SEARCH_DEADLINE_EXCEEDED"
            assert waiting(engine) == 0
    with scheduling.serving_slot(engine, first, settings, building=True):
        pass


def test_durable_admission_cannot_extend_an_existing_deadline(setup):
    with execution_deadline(10):
        before = remaining_seconds()
        with budget(setup["runtime"], claims(setup)):
            assert remaining_seconds() <= before


def test_queued_public_request_rechecks_revoked_credentials_and_releases_slots(setup, monkeypatch):
    from search_platform.search import api

    f = setup
    app = f["client"].app
    monkeypatch.setattr(app.state.settings, "search_scalable_enabled", True)
    monkeypatch.setattr(app.state.settings, "search_build_concurrency", 1)
    started, release = Event(), Event()

    def fail_after_wait(*args, **kwargs):
        started.set()
        assert release.wait(3)
        raise AcceptanceError(409, "COMPILED_PROFILE_REQUIRED", "Controlled failed execution")

    monkeypatch.setattr(api, "execute", fail_after_wait)

    def request():
        return f["client"].post(
            "/v1/search",
            json={"q": "shared"},
            headers={"Authorization": "Bearer " + f["tokens"][0]},
        )

    try:
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(request)
            assert started.wait(3)
            second = pool.submit(request)
            try:
                wait_for(lambda: waiting(app.state.engine) == 1)
                assert app.state.engine.pool.checkedout() == 1
                with f["admin"].begin() as c:
                    c.execute(
                        text(
                            "UPDATE platform.source_registration SET credential_version=credential_version+1 WHERE tenant_id=:tenant AND source_id='source'"
                        ),
                        {"tenant": f["tenants"][0]},
                    )
            finally:
                release.set()
            assert first.result(timeout=3).status_code == 409
            response = second.result(timeout=3)
            assert response.status_code == 401
            assert response.json()["error"]["code"] == "AUTHENTICATION_FAILED"
        assert waiting(app.state.engine) == 0
        assert app.state.engine.pool.checkedout() == 0
    finally:
        release.set()
