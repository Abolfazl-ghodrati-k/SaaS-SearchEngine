"""Opt-in, payload-free request diagnostics shared with synchronous handlers."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from threading import Lock, get_native_id
from time import perf_counter, thread_time_ns
from typing import Any, Callable, ParamSpec, TypeVar, cast
from weakref import WeakKeyDictionary

from sqlalchemy import Connection, Engine
from sqlalchemy.pool import QueuePool

P = ParamSpec("P")
T = TypeVar("T")
current: ContextVar[dict[str, float] | None] = ContextVar("request_performance", default=None)
timeline: ContextVar[list[dict[str, Any]] | None] = ContextVar("request_timeline", default=None)
origin: ContextVar[float] = ContextVar("request_origin", default=0)
framework_cursor: ContextVar[float | None] = ContextVar("framework_cursor", default=None)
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
            record("pool_checkout_all", started)
            yield connection
    finally:
        if not acquired:
            complete_checkout()


@contextmanager
def measuring(enabled: bool, started: float | None = None) -> Iterator[dict[str, float] | None]:
    values: dict[str, float] | None = {} if enabled else None
    token = current.set(values)
    events_token = timeline.set([] if enabled else None)
    initial = perf_counter() if started is None else started
    origin_token = origin.set(initial)
    framework_token = framework_cursor.set(initial if enabled else None)
    try:
        yield values
    finally:
        current.reset(token)
        timeline.reset(events_token)
        origin.reset(origin_token)
        framework_cursor.reset(framework_token)


def record(name: str, started: float, *, ended: float | None = None) -> float:
    values = current.get()
    if values is None:
        return started if ended is None else ended
    ended = perf_counter() if ended is None else ended
    if values is not None:
        values[name + "_ms"] = values.get(name + "_ms", 0) + (ended - started) * 1000
        values[name + "_count"] = values.get(name + "_count", 0) + 1
        event(
            name,
            started,
            duration_ms=(ended - started) * 1000,
            end_ms=(ended - origin.get()) * 1000,
        )
    return ended


def framework_step(name: str) -> float | None:
    """Wall between actual ASGI/dependency/dispatch boundaries, never CPU.

    Routing, body validation and event-loop handoffs may include scheduling and
    other tasks. Only the separately sampled sync worker thread CPU is request CPU.
    """
    started = framework_cursor.get()
    if started is not None:
        ended = record("framework." + name, started)
        # Share the observed endpoint with the next interval. Sampling again
        # after recording loses real bookkeeping/scheduling wall between them.
        framework_cursor.set(ended)
        return ended
    return None


def event(name: str, started: float, **numbers: float) -> None:
    events = timeline.get()
    if events is not None:
        if len(events) < 512:
            events.append(
                {
                    "stage": name,
                    "start_ms": (started - origin.get()) * 1000,
                    "thread_id": get_native_id(),
                    **numbers,
                }
            )
        elif (values := current.get()) is not None:
            values["timeline_dropped"] = values.get("timeline_dropped", 0) + 1


@contextmanager
def span(name: str) -> Iterator[None]:
    started = perf_counter()
    try:
        yield
    finally:
        record(name, started)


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
        ("prepare_contextual_request", "preparation"),
        ("acquire_indexed_budget", "admission"),
        ("finalize_indexed_request", "publication"),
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


async def dispatched(name: str, function: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """One supported Starlette/AnyIO thread-pool submission, as for a sync route.

    Submission-to-entry bounds token and worker scheduling plus wrapper overhead;
    it never includes the function's execution. CPU is sampled on the same worker.
    No executor, limiter change or global framework patch is introduced.
    """
    from starlette.concurrency import run_in_threadpool

    if current.get() is None:
        return await run_in_threadpool(function, *args, **kwargs)
    submitted = framework_step("to_" + name)
    assert submitted is not None
    completed: float | None = None

    def invoke() -> T:
        nonlocal completed
        started, cpu = perf_counter(), thread_time_ns()
        record(name + ".dispatch", submitted, ended=started)
        try:
            return function(*args, **kwargs)
        finally:
            completed = perf_counter()
            used_cpu = (thread_time_ns() - cpu) / 1e6
            record(name + ".execution", started, ended=completed)
            event(name + ".thread_cpu", started, cpu_ms=used_cpu)

    try:
        return await run_in_threadpool(invoke)
    finally:
        if completed is not None:
            framework_cursor.set(completed)
            framework_step(name + "_return")


def dispatched_route(function: Callable[P, T]) -> Callable[P, Any]:
    # v2 routes return Response directly. FastAPI therefore keeps the same
    # response-model bypass, with exactly one thread-pool call for sync work.
    @wraps(function)
    async def route(*args: P.args, **kwargs: P.kwargs) -> T:
        return await dispatched("handler", function, *args, **kwargs)

    return route


def partition(events: list[dict[str, Any]], total_ms: float, dropped: int = 0) -> dict[str, Any]:
    """Interval sweep/union, declared precedence; nested/parallel work counted once.

    Tolerance fixed before smoke: max(1ms, 1% total) unexplained. All residual
    remains published. Reconciliation arithmetic tolerance is 1 microsecond.
    SQL/client waits include server and client work: they are external CALL wall
    intervals, never a claim of physical I/O wait or pure Python CPU elsewhere.
    """
    buckets = (
        "sql_external",
        "engine_external",
        "connection_acquisition",
        "dispatch_queue",
        "response",
        "request_receive",
        "observed_execution",
        "framework_wall",
        "unexplained",
    )
    spans = []
    malformed = False
    for event_ in events:
        name = event_["stage"]
        duration = event_.get("duration_ms")
        if duration is None:
            continue
        a, b = event_["start_ms"], event_["start_ms"] + duration
        if not (0 <= a <= b <= total_ms + 0.001):
            malformed = True
        a, b = max(0.0, a), min(total_ms, b)
        if name == "sql" or name in ("dbapi_commit", "dbapi_rollback", "pool_pre_ping"):
            category = "sql_external"
        elif name.startswith("opensearch_transport."):
            category = "engine_external"
        elif name == "pool_checkout_all":
            category = "connection_acquisition"  # includes setup; not pure pool queue
        elif name.endswith(".dispatch"):
            category = "dispatch_queue"
        elif name in ("response_send", "contextual_serialize", "contextual_response"):
            category = "response"
        elif name == "request_receive":
            category = "request_receive"
        elif name.startswith("framework."):
            category = "framework_wall"
        elif name.endswith(".execution") or name in ("lazy_import", "engine_json_decode"):
            category = "observed_execution"
        else:
            continue  # unknown/generic enclosing spans never erase residual
        if b > a:
            spans.append((a, b, buckets.index(category)))
    points = sorted({0.0, total_ms, *(x for a, b, _ in spans for x in (a, b))})
    values = dict.fromkeys(buckets, 0.0)
    for a, b in zip(points, points[1:]):
        active = [c for start, end, c in spans if start <= a and end >= b]
        values[buckets[min(active) if active else len(buckets) - 1]] += b - a
    error = abs(sum(values.values()) - total_ms)
    tolerance = max(1.0, total_ms * 0.01)
    return {
        "wall_ms": values,
        "total_ms": total_ms,
        "reconciliation_error_ms": error,
        "residual_tolerance_ms": tolerance,
        "dropped": dropped,
        "valid": not dropped
        and not malformed
        and error <= 0.001
        and values["unexplained"] <= tolerance,
        "precedence": buckets,
    }
