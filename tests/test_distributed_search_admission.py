"""Real shared tenant/global budgets, expiry, source isolation and deadlines."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup

from search_platform.contracts.errors import AcceptanceError
from search_platform.search import admission
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


@pytest.fixture
def limited(setup):
    f = setup
    with f["admin"].connect() as connection:
        policy = dict(
            connection.execute(text("SELECT * FROM platform.search_budget_policy")).mappings().one()
        )
    yield f
    with f["admin"].begin() as connection:
        connection.execute(
            text("DELETE FROM platform.search_request_lease WHERE tenant_id IN (:a,:b)"),
            {"a": f["tenants"][0], "b": f["tenants"][1]},
        )
        connection.execute(
            text(
                "UPDATE platform.search_budget_policy SET global_rate=:global_rate,tenant_rate=:tenant_rate,global_capacity=:global_capacity,tenant_capacity=:tenant_capacity,tokens=:tokens,updated_at=:updated_at"
            ),
            policy,
        )


def claims(f, index=0):
    return verify_bearer("Bearer " + f["tokens"][index], f["settings"])


def test_two_independent_connections_share_tenant_and_global_concurrency(limited):
    f = limited
    with f["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.search_budget_policy SET global_capacity=2,tenant_capacity=1")
        )
    with ExitStack() as held:
        held.enter_context(admission.budget(f["runtime"], claims(f)))
        other_source = verify_bearer("Bearer " + f["other"], f["settings"])
        with pytest.raises(AcceptanceError) as rejection:
            with admission.budget(f["runtime"], other_source):
                pytest.fail("Same-tenant source bypassed shared concurrency")
        assert rejection.value.status == 429
        held.enter_context(admission.budget(f["runtime"], claims(f, 1)))
        with f["admin"].connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM platform.search_request_lease")
                ).scalar_one()
                == 2
            )
    with f["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.search_request_lease")
            ).scalar_one()
            == 0
        )


def test_concurrent_acquisition_has_one_global_winner_and_foreign_release_loses(limited):
    f = limited
    with f["admin"].begin() as connection:
        connection.execute(text("UPDATE platform.search_budget_policy SET global_capacity=1"))

    def acquire(index):
        with authenticated_transaction(f["runtime"], claims(f, index)) as (connection, _):
            return connection.execute(text("SELECT platform.acquire_search_budget()")).scalar_one()

    with ThreadPoolExecutor(2) as pool:
        tokens = list(pool.map(acquire, (0, 1)))
    assert sum(token is not None for token in tokens) == 1
    owner = next(i for i, token in enumerate(tokens) if token is not None)
    token = tokens[owner]
    with authenticated_transaction(f["runtime"], claims(f, 1 - owner)) as (connection, _):
        connection.execute(
            text("SELECT platform.release_search_budget(CAST(:token AS uuid))"), {"token": token}
        )
    with f["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE token=:token"),
                {"token": token},
            ).scalar_one()
            == 1
        )
    with authenticated_transaction(f["runtime"], claims(f, owner)) as (connection, _):
        connection.execute(
            text("SELECT platform.release_search_budget(CAST(:token AS uuid))"), {"token": token}
        )


def test_tenant_rate_survives_request_completion_and_db_clock_expiry_recovers(limited):
    f = limited
    with f["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.search_budget_policy SET tenant_rate=1,global_rate=1,tokens=1")
        )
    with admission.budget(f["runtime"], claims(f)):
        pass
    with pytest.raises(AcceptanceError) as rejected:
        with admission.budget(f["runtime"], claims(f)):
            pass
    assert rejected.value.status == 429
    with f["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.search_budget_policy SET updated_at=clock_timestamp()-interval '2 seconds'"
            )
        )
        connection.execute(
            text(
                "UPDATE platform.search_tenant_budget SET updated_at=clock_timestamp()-interval '2 seconds' WHERE tenant_id=:t"
            ),
            {"t": f["tenants"][0]},
        )
        connection.execute(
            text(
                "INSERT INTO platform.search_request_lease SELECT :token,r.tenant_id,r.source_id,r.principal_id,r.credential_version,clock_timestamp()-interval '1 second' FROM platform.source_registration r WHERE tenant_id=:t AND source_id='source'"
            ),
            {"token": uuid4(), "t": f["tenants"][0]},
        )
    with admission.budget(f["runtime"], claims(f)):
        with f["admin"].connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                    {"t": f["tenants"][0]},
                ).scalar_one()
                == 1
            )


def test_request_deadline_and_dependency_failure_release_reservation(limited, monkeypatch):
    f = limited
    clock = [1.0]
    monkeypatch.setattr(admission, "monotonic", lambda: clock[0])
    with pytest.raises(AcceptanceError) as rejected:
        with admission.budget(f["runtime"], claims(f)):
            clock[0] = 32.0
            admission.check_deadline()
    assert rejected.value.status == 503 and rejected.value.error.code == "SEARCH_DEADLINE_EXCEEDED"
    with pytest.raises(RuntimeError):
        with admission.budget(f["runtime"], claims(f)):
            raise RuntimeError("engine failure")
    with f["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )


def test_runtime_cannot_inspect_or_edit_shared_policy_and_worker_cannot_acquire(limited):
    f = limited
    for statement in (
        "SELECT * FROM platform.search_request_lease",
        "UPDATE platform.search_budget_policy SET global_capacity=1000",
    ):
        with pytest.raises(DBAPIError):
            with authenticated_transaction(f["runtime"], claims(f)) as (connection, _):
                connection.execute(text(statement))
    with f["admin"].connect() as connection:
        for table in ("search_budget_policy", "search_tenant_budget", "search_request_lease"):
            assert connection.execute(
                text(
                    "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid=CAST(:table AS regclass)"
                ),
                {"table": "platform." + table},
            ).scalar_one()
        assert not connection.execute(
            text(
                "SELECT has_function_privilege('search_worker','platform.acquire_search_budget()','EXECUTE')"
            )
        ).scalar_one()


def test_real_process_kill_preserves_budget_until_db_clock_expiry(limited):
    from rich_crash_support import kill_at

    f = limited
    with f["admin"].begin() as connection:
        connection.execute(text("UPDATE platform.search_budget_policy SET tenant_capacity=1"))
    kill_at(f, "search_budget", "search_budget_committed")
    with pytest.raises(AcceptanceError) as rejected:
        with admission.budget(f["runtime"], claims(f)):
            pass
    assert rejected.value.status == 429
    with f["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.search_request_lease SET expires_at=clock_timestamp()-interval '1 second' WHERE tenant_id=:t"
            ),
            {"t": f["tenants"][0]},
        )
    with admission.budget(f["runtime"], claims(f)):
        pass


def test_admitted_search_keeps_its_bounded_pool_slot_across_committed_transactions(setup):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from search_platform.infrastructure.database import build_engine
    from search_platform.tenancy.authentication import authenticated_transaction

    claims = verify_bearer("Bearer " + setup["tokens"][0], setup["settings"])
    engine = build_engine(setup["settings"].model_copy(update={"database_pool_size": 1}))
    waiting = Event()

    def competitor():
        waiting.set()
        with admission.budget(engine, claims) as connection:
            assert connection is not None
        return True

    try:
        with ThreadPoolExecutor(max_workers=1) as threads:
            with admission.budget(engine, claims) as connection:
                assert not connection.in_transaction(), "Admission must commit before engine I/O"
                future = threads.submit(competitor)
                assert waiting.wait(timeout=2)
                assert not future.done()
                with authenticated_transaction(connection, claims, compact=True) as (
                    transaction,
                    _,
                ):
                    backend = transaction.execute(text("SELECT pg_backend_pid()")).scalar_one()
                assert not connection.in_transaction()
                # Cursor/presentation work begins another current source-fenced
                # transaction on the same slot, rather than queuing behind admissions.
                with authenticated_transaction(connection, claims, compact=True) as (
                    transaction,
                    _,
                ):
                    assert (
                        transaction.execute(text("SELECT pg_backend_pid()")).scalar_one() == backend
                    )
            assert future.result(timeout=5)
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT COALESCE(current_setting('app.tenant_id',true),'')")
                ).scalar_one()
                == ""
            )
        with setup["admin"].connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                    {"t": setup["tenants"][0]},
                ).scalar_one()
                == 0
            )
    finally:
        engine.dispose()


def test_closed_source_cannot_consume_token_or_create_reservation(limited):
    f = limited
    with f["admin"].begin() as connection:
        connection.execute(
            text(
                "INSERT INTO platform.source_search_policy VALUES(:t,'source',false,'closed test',clock_timestamp())"
            ),
            {"t": f["tenants"][0]},
        )
        before = dict(
            connection.execute(text("SELECT * FROM platform.search_budget_policy")).mappings().one()
        )
        tenant_before = (
            connection.execute(
                text("SELECT * FROM platform.search_tenant_budget WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            )
            .mappings()
            .all()
        )
    with pytest.raises(AcceptanceError) as rejected:
        with admission.budget(f["runtime"], claims(f)):
            pytest.fail("Closed source acquired a reservation")
    assert rejected.value.status == 403 and rejected.value.error.code == "TRAFFIC_NOT_ADMITTED"
    with f["admin"].connect() as connection:
        assert (
            dict(
                connection.execute(text("SELECT * FROM platform.search_budget_policy"))
                .mappings()
                .one()
            )
            == before
        )
        assert (
            connection.execute(
                text("SELECT * FROM platform.search_tenant_budget WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            )
            .mappings()
            .all()
            == tenant_before
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
