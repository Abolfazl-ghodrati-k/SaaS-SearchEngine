"""Opt-in bounded, payload-free diagnostics for slow search requests."""

import asyncio
import hashlib
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from time import monotonic, perf_counter, time_ns
from typing import Any


@dataclass
class Trace:
    sql: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=32))
    statements: int = 0


current: ContextVar[Trace | None] = ContextVar("slow_search", default=None)


@contextmanager
def capture(enabled: bool) -> Iterator[Trace | None]:
    trace = Trace() if enabled else None
    token = current.set(trace)
    try:
        yield trace
    finally:
        current.reset(token)


def sql(statement: str, started: float, backend: int | None) -> None:
    trace = current.get()
    if trace is not None:
        trace.statements += 1
        trace.sql.append(
            {
                # Hash only SQL template, never parameters or a printable SQL body.
                "fingerprint": hashlib.sha256(statement.encode()).hexdigest()[:16],
                "ms": (perf_counter() - started) * 1000,
                "backend_pid": backend,
            }
        )


def pressure() -> dict[str, str]:
    result = {}
    for name, location in (
        ("cgroup_cpu", "/sys/fs/cgroup/cpu.stat"),
        ("cgroup_pressure", "/sys/fs/cgroup/cpu.pressure"),
        ("host_cpu_pressure", "/proc/pressure/cpu"),
    ):
        try:
            with Path(location).open() as file:
                result[name] = file.read(2048)
        except OSError:
            pass
    return result


class SlowRequests:
    """At most 64 events retained for 10 minutes, within this API process."""

    def __init__(self) -> None:
        self.lock = Lock()
        self.events: deque[tuple[float, dict[str, Any]]] = deque(maxlen=64)
        self.loop_lag_ms = 0.0
        self.lag_samples: deque[dict[str, float | int]] = deque(maxlen=16)

    def _expire(self, now: float) -> None:
        while self.events and self.events[0][0] <= now - 600:
            self.events.popleft()

    def append(self, value: dict[str, Any]) -> None:
        with self.lock:
            now = monotonic()
            self._expire(now)
            self.events.append((now, value))

    def snapshot(self) -> list[dict[str, Any]]:
        # Internal diagnostics only: no new public endpoint or customer identity.
        from copy import deepcopy

        with self.lock:
            self._expire(monotonic())
            return deepcopy([value for _, value in self.events])

    async def heartbeat(self) -> None:
        while True:
            started = perf_counter()
            await asyncio.sleep(1)
            self.loop_lag_ms = max(0, (perf_counter() - started - 1) * 1000)
            self.lag_samples.append(
                {"utc_ns": time_ns(), "monotonic": perf_counter(), "lag_ms": self.loop_lag_ms}
            )
            with self.lock:
                self._expire(monotonic())
