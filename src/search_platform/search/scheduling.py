"""Bounded process-local waiting before durable search admission and checkout.

Database admission remains authoritative across replicas. Local waiting avoids
spending pooled connections on requests that cannot yet build a snapshot, and
leaves a slot available for cursor release and failure cleanup.
"""

from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Condition, Lock
from time import monotonic, perf_counter
from weakref import WeakKeyDictionary

from sqlalchemy import Engine
from sqlalchemy.pool import QueuePool

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.performance import current, record
from search_platform.search.admission import check_deadline, remaining_seconds
from search_platform.tenancy.authentication import Claims

MAX_WAITERS = 32


@dataclass(eq=False)
class Waiting:
    source: tuple[str, str]
    building: bool
    builds: int


class Scheduler:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.condition = Condition()
        self.waiters: deque[Waiting] = deque()
        self.active = 0
        self.builds: dict[tuple[str, str], int] = {}

    def eligible(self, waiter: Waiting) -> bool:
        return not waiter.building or self.builds.get(waiter.source, 0) < waiter.builds


_lock = Lock()
_schedulers: WeakKeyDictionary[Engine, Scheduler] = WeakKeyDictionary()


@contextmanager
def serving_slot(
    engine: Engine, claims: Claims, settings: Settings, *, building: bool
) -> Iterator[None]:
    pool = engine.pool
    if not isinstance(pool, QueuePool):
        raise ValueError("Search scheduling requires the bounded application pool")
    with _lock:
        scheduler = _schedulers.get(engine)
        if scheduler is None:
            scheduler = Scheduler(max(1, pool.size() - 1))
            _schedulers[engine] = scheduler
    waiter = Waiting(
        (claims.tenant_id, claims.source_id), building, settings.search_build_concurrency
    )
    until = monotonic() + min(settings.search_execution_seconds, remaining_seconds())
    started = perf_counter()
    acquired = False
    try:
        with scheduler.condition:
            if len(scheduler.waiters) >= MAX_WAITERS:
                raise AcceptanceError(
                    429,
                    "SEARCH_RATE_OR_CONCURRENCY_LIMIT",
                    "Search waiting capacity is exhausted.",
                    retryable=True,
                )
            scheduler.waiters.append(waiter)
            phases = current.get()
            if phases is not None:
                phases["serving_waiters"] = len(scheduler.waiters)
                phases["serving_capacity"] = scheduler.capacity
            try:
                while True:
                    check_deadline()
                    remaining = until - monotonic()
                    if remaining <= 0:
                        raise AcceptanceError(
                            503,
                            "SEARCH_DEADLINE_EXCEEDED",
                            "Search request deadline exceeded.",
                            retryable=True,
                        )
                    first = next((w for w in scheduler.waiters if scheduler.eligible(w)), None)
                    if scheduler.active < scheduler.capacity and first is waiter:
                        scheduler.waiters.remove(waiter)
                        scheduler.active += 1
                        if building:
                            scheduler.builds[waiter.source] = (
                                scheduler.builds.get(waiter.source, 0) + 1
                            )
                        acquired = True
                        scheduler.condition.notify_all()
                        break
                    scheduler.condition.wait(remaining)
            finally:
                if not acquired:
                    scheduler.waiters.remove(waiter)
                    scheduler.condition.notify_all()
        record("serving_queue_wait", started)
        yield
    finally:
        if not acquired:
            record("serving_queue_wait", started)
        else:
            with scheduler.condition:
                scheduler.active -= 1
                if building:
                    scheduler.builds[waiter.source] -= 1
                    if scheduler.builds[waiter.source] == 0:
                        del scheduler.builds[waiter.source]
                scheduler.condition.notify_all()
