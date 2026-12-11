"""Source-private read of operator restricted-traffic policy."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic, perf_counter
from typing import cast
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.performance import measured_connect, record
from search_platform.tenancy.authentication import Claims, authenticated_transaction

_deadline: ContextVar[float | None] = ContextVar("search_deadline", default=None)


@contextmanager
def budget(engine: Engine, claims: Claims) -> Iterator[Connection]:
    """One database-fenced reservation across every API replica.

    Runtime roles cannot change policy or inspect another source's lease. Process
    loss holds a conservative five-minute reservation until database-clock expiry.
    The cooperative request deadline is checked between bounded dependency calls.
    """
    # Keep one bounded pooled slot for the admitted request. Returning the slot
    # after admission lets competing admissions starve already leased executions.
    # Acquisition still commits durably before any engine I/O, and each later
    # canonical/cursor/release transaction begins with a fresh source fence.
    started = perf_counter()
    with measured_connect(engine) as connection:
        record("pool_checkout", started)
        token = _acquire(connection, claims)
        previous = _deadline.get()
        deadline = monotonic() + 30
        context = _deadline.set(min(previous, deadline) if previous is not None else deadline)
        try:
            yield connection
            check_deadline()
        finally:
            _deadline.reset(context)
            _release(connection, claims, token)


def _acquire(connection: Connection, claims: Claims) -> UUID:
    with authenticated_transaction(connection, claims, compact=True) as (transaction, identity):
        admitted, token = transaction.execute(
            text("""SELECT admitted,CASE WHEN admitted IS FALSE THEN NULL
              ELSE platform.acquire_search_budget() END FROM
              (SELECT (SELECT admitted FROM platform.source_search_policy
                WHERE tenant_id=:tenant AND source_id=:source) AS admitted) policy"""),
            {"tenant": identity.tenant_id, "source": identity.source_id},
        ).one()
        if admitted is False:
            raise AcceptanceError(
                403,
                "TRAFFIC_NOT_ADMITTED",
                "This source is outside the admitted serving rollout.",
            )
    if token is None:
        raise AcceptanceError(
            429,
            "SEARCH_RATE_OR_CONCURRENCY_LIMIT",
            "Search admission budget is exhausted.",
            retryable=True,
        )
    return cast(UUID, token)


def _release(connection: Connection, claims: Claims, token: UUID) -> None:
    try:
        with authenticated_transaction(connection, claims, compact=True) as (
            transaction,
            _,
        ):
            transaction.execute(
                text("SELECT platform.release_search_budget(CAST(:token AS uuid))"),
                {"token": token},
            )
    except AcceptanceError:
        # Revocation closes serving. Its committed private reservation
        # remains conservatively held until database-clock expiry.
        pass


@contextmanager
def detached_budget(engine: Engine, claims: Claims) -> Iterator[None]:
    """Hold the durable lease while leaving the pool free for independent proofs."""
    with measured_connect(engine) as connection:
        token = _acquire(connection, claims)
    try:
        yield
        check_deadline()
    finally:
        with measured_connect(engine) as connection:
            _release(connection, claims, token)


def check_deadline() -> None:
    deadline = _deadline.get()
    if deadline is not None and monotonic() >= deadline:
        raise AcceptanceError(
            503, "SEARCH_DEADLINE_EXCEEDED", "Search request deadline exceeded.", retryable=True
        )


def remaining_seconds() -> float:
    deadline = _deadline.get()
    return max(0, deadline - monotonic()) if deadline is not None else 30


@contextmanager
def execution_deadline(seconds: float) -> Iterator[None]:
    """A configured sub-deadline can shorten, but never extend, admission's deadline."""
    previous = _deadline.get()
    deadline = monotonic() + seconds
    context = _deadline.set(min(previous, deadline) if previous is not None else deadline)
    try:
        yield
        check_deadline()
    finally:
        _deadline.reset(context)
