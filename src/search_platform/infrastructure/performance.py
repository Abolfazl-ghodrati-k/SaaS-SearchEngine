"""Opt-in, payload-free request diagnostics shared with synchronous handlers."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from threading import Lock
from time import perf_counter
from typing import Callable, ParamSpec, TypeVar, cast
from weakref import WeakKeyDictionary

from sqlalchemy import Connection, Engine
from sqlalchemy.pool import QueuePool

P = ParamSpec("P")
T = TypeVar("T")
current: ContextVar[dict[str, float] | None] = ContextVar("request_performance", default=None)
_checkout_lock = Lock()
_checkouts: WeakKeyDictionary[QueuePool, dict[str, int]] = WeakKeyDictionary()


@contextmanager
def measured_connect(engine: Engine) -> Iterator[Connection]:
    values = current.get()
    if values is None:
        with engine.connect() as connection:
            yield connection
        return
    pool = cast(QueuePool, engine.pool)
    started = perf_counter()
    with _checkout_lock:
        counts = _checkouts.setdefault(pool, {"pending": 0, "waiting": 0})
        waiting = pool.checkedout() >= pool.size()  # build_engine fixes overflow at zero
        counts["pending"] += 1
        counts["waiting"] += int(waiting)
        values["pool_checkout_pending_peak"] = max(
            values.get("pool_checkout_pending_peak", 0), counts["pending"]
        )
        values["pool_waiting_requests_peak"] = max(
            values.get("pool_waiting_requests_peak", 0), counts["waiting"]
        )
    acquired = False

    def complete_checkout() -> None:
        nonlocal acquired
        with _checkout_lock:
            counts["pending"] -= 1
            counts["waiting"] -= int(waiting)
        acquired = True
        if waiting:
            record("pool_waiting_checkout", started)

    try:
        with engine.connect() as connection:
            complete_checkout()
            yield connection
    finally:
        if not acquired:
            complete_checkout()


@contextmanager
def measuring(enabled: bool) -> Iterator[dict[str, float] | None]:
    values: dict[str, float] | None = {} if enabled else None
    token = current.set(values)
    try:
        yield values
    finally:
        current.reset(token)


def record(name: str, started: float) -> None:
    values = current.get()
    if values is not None:
        values[name + "_ms"] = values.get(name + "_ms", 0) + (perf_counter() - started) * 1000
        values[name + "_count"] = values.get(name + "_count", 0) + 1


def timed(name: str) -> Callable[[Callable[P, T]], Callable[P, T]]:
    def decorate(function: Callable[P, T]) -> Callable[P, T]:
        @wraps(function)
        def measured(*args: P.args, **kwargs: P.kwargs) -> T:
            if current.get() is None:
                return function(*args, **kwargs)
            started = perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                record(name, started)

        return measured

    return decorate


def sql_category(statement: str) -> str:
    for fragment, category in (
        ("authenticate_source_context", "authorization"),
        ("catalog_candidate_payloads", "candidate_proofs"),
        ("search_candidate_proofs", "candidate_proofs"),
        ("search_budget", "admission"),
        ("reserve_exact_snapshot", "admission"),
        ("exact_search_snapshot", "cursor"),
        ("search_cursor", "cursor"),
        ("search_generation", "generation"),
        ("generation_plan", "plan"),
        ("lexical_registry_compilation", "configuration"),
    ):
        if fragment in statement:
            return "sql." + category
    return "sql.other"
