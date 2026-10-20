"""Disposable Phase 1 entry point; never imported by the production application.

Run against the frozen image with this directory on PYTHONPATH. No credentials,
parameters, cursor contents, query bodies or result bodies enter the trace.
All clocks are monotonic within a process; UTC is a correlation anchor only.
"""

import asyncio
import fcntl
import gc
import hashlib
import importlib.metadata
import json
import logging
import os
import re
import time
from contextvars import ContextVar
from functools import wraps
from pathlib import Path

import anyio.to_thread
from sqlalchemy import event
from sqlalchemy.engine import Engine

TRACE = ContextVar("phase1_trace", default=None)
LOG = logging.getLogger("phase1")
MAX_EVENTS = 256


def fingerprint(statement):
    # Strip literals and DBAPI bind names, never record parameter values.
    statement = re.sub(r"'(?:''|[^'])*'", "?", statement)
    statement = re.sub(r"%\([^)]+\)s|:[a-zA-Z_]\w*", "?", statement)
    statement = " ".join(statement.split())
    return hashlib.sha256(statement.encode()).hexdigest()[:16], statement


def add_event(name, start, **extra):
    trace = TRACE.get()
    if trace is not None:
        if len(trace["events"]) < MAX_EVENTS:
            trace["events"].append(
                {
                    "name": name,
                    "start_ms": (start - trace["start"]) * 1000,
                    "ms": (time.perf_counter() - start) * 1000,
                    **extra,
                }
            )
        else:
            trace["dropped_events"] += 1


def wrap(function, name):
    @wraps(function)
    def measured(*args, **kwargs):
        if TRACE.get() is None:
            return function(*args, **kwargs)
        start, cpu = time.perf_counter(), time.thread_time()
        try:
            return function(*args, **kwargs)
        finally:
            add_event(name, start, thread_cpu_ms=(time.thread_time() - cpu) * 1000)

    return measured


class Timeline:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] not in (
            "/v1/search",
            "/v1/search/cursors/release",
        ):
            return await self.app(scope, receive, send)
        start = time.perf_counter()
        trace = {
            "start": start,
            "utc_ns": time.time_ns(),
            "pid": os.getpid(),
            "route": scope["path"],
            "events": [],
            "dropped_events": 0,
        }
        token = TRACE.set(trace)

        async def observed(message):
            if message["type"] == "http.response.start":
                trace["status"] = message["status"]
                add_event("response_start", time.perf_counter())
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                add_event("response_body_sent", time.perf_counter())

        try:
            await self.app(scope, receive, observed)
        finally:
            trace.update(
                request_id=scope.get("state", {}).get("request_id"),
                ms=(time.perf_counter() - start) * 1000,
            )
            trace.pop("start")
            TRACE.reset(token)
            LOG.info("phase1_trace %s", json.dumps(trace, separators=(",", ":")))


def install():
    from search_platform.configuration import compiled_index_construction as compiled
    from search_platform.infrastructure import database
    from search_platform.infrastructure.opensearch import OpenSearch
    from search_platform.search import indexed

    original_build = database.build_engine

    def build(settings):
        engine = original_build(settings)
        engine.pool._pool.get = wrap(engine.pool._pool.get, "pool_queue_get")

        @event.listens_for(engine, "checkout")
        def checkout(dbapi, entry, proxy):
            entry.info["phase1_hold"] = (time.perf_counter(), TRACE.get())
            if TRACE.get() is not None:
                TRACE.get()["pool"] = {
                    "size": engine.pool.size(),
                    "overflow": engine.pool.overflow(),
                    "checkedout": engine.pool.checkedout(),
                }

        @event.listens_for(engine, "checkin")
        def checkin(dbapi, entry):
            held = entry.info.pop("phase1_hold", None)
            if held is not None and held[1] is not None:
                # Context must still be the owning HTTP operation.
                add_event("connection_hold", held[0])

        @event.listens_for(engine, "begin")
        def begin(c):
            c.info["phase1_transaction"] = time.perf_counter()

        @event.listens_for(engine, "before_cursor_execute")
        def before(c, cursor, statement, params, context, many):
            if TRACE.get() is not None:
                context.phase1_start = time.perf_counter()
                context.phase1_cpu = time.thread_time()

        @event.listens_for(engine, "after_cursor_execute")
        def after(c, cursor, statement, params, context, many):
            start = getattr(context, "phase1_start", None)
            if start is not None:
                digest, normalized = fingerprint(statement)
                add_event(
                    "sql",
                    start,
                    fingerprint=digest,
                    statement=normalized,
                    rows=cursor.rowcount,
                    thread_cpu_ms=(time.thread_time() - context.phase1_cpu) * 1000,
                )

        for name in ("commit", "rollback"):
            # The DBAPI wrapper below measures completion, including server wait.
            def finish(c, label=name):
                start = c.info.pop("phase1_transaction", None)
                if start is not None:
                    add_event("transaction_body_until_" + label, start)

            event.listen(engine, name, finish)
        return engine

    database.build_engine = build
    Engine.connect = wrap(Engine.connect, "checkout_including_pre_ping")
    for name in ("commit", "rollback"):
        setattr(
            database.DeadlineConnection,
            name,
            wrap(getattr(database.DeadlineConnection, name), "dbapi_" + name),
        )
    for module, names in (
        (compiled, ("_verify_plan_binding", "_load_artifact")),
        (indexed, ("compile_query", "_parse_page", "_facets", "selected_offer")),
    ):
        for name in names:
            setattr(module, name, wrap(getattr(module, name), name))

    original_request = OpenSearch.request

    @wraps(original_request)
    def request(adapter, method, path, **kwargs):
        start = time.perf_counter()
        response = None
        try:
            response = original_request(adapter, method, path, **kwargs)
            return response
        finally:
            extra = {"method": method, "kind": "search" if path == "/_search" else "pit"}
            if TRACE.get() is not None and response is not None:
                try:
                    took = response.json().get("took")
                    if isinstance(took, (int, float)):
                        extra["engine_took_ms"] = took
                except (ValueError, AttributeError):
                    pass
            add_event("opensearch", start, **extra)

    OpenSearch.request = request
    original_run = anyio.to_thread.run_sync

    async def run_sync(function, *args, **kwargs):
        if TRACE.get() is None:
            return await original_run(function, *args, **kwargs)
        scheduled = time.perf_counter()

        def dispatched(*values):
            add_event(
                "thread_dispatch",
                scheduled,
                callable=getattr(function, "__name__", type(function).__name__),
            )
            return wrap(function, "thread_work")(*values)

        return await original_run(dispatched, *args, **kwargs)

    anyio.to_thread.run_sync = run_sync


async def heartbeat():
    target = time.perf_counter() + 0.02
    maximum, samples, report = 0, 0, time.perf_counter()
    while True:
        await asyncio.sleep(max(0, target - time.perf_counter()))
        now = time.perf_counter()
        maximum = max(maximum, (now - target) * 1000)
        samples += 1
        target = now + 0.02
        if now - report >= 1:
            limiter = anyio.to_thread.current_default_thread_limiter()
            LOG.info(
                "phase1_runtime %s",
                json.dumps(
                    {
                        "utc_ns": time.time_ns(),
                        "pid": os.getpid(),
                        "loop_lag_max_ms": maximum,
                        "samples": samples,
                        "thread_borrowed": limiter.borrowed_tokens,
                        "thread_limit": limiter.total_tokens,
                    }
                ),
            )
            maximum, samples, report = 0, 0, now


def create_app():
    # Exact total 5 for C uses independent 2+3 pools in the same CPU/memory cgroup.
    pools = [int(n) for n in os.environ.get("PHASE1_POOLS", "5").split(",")]
    assert all(1 <= n <= 10 for n in pools) and len(pools) <= 2
    with Path("/tmp/phase1-pool-slot").open("a+") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        file.seek(0)
        slot = int(file.read() or "0")
        assert slot < len(pools), "Unexpected worker restart; invalidate experiment"
        file.seek(0)
        file.truncate()
        file.write(str(slot + 1))
    os.environ["DATABASE_POOL_SIZE"] = str(pools[slot])
    if os.environ.get("PHASE1_LIGHT") != "true":
        install()
    from contextlib import asynccontextmanager, suppress

    from search_platform.main import app

    if os.environ.get("PHASE1_CPU_PROFILE") == "true":
        # Separate diagnostic only. A process clock remains monotonic when the
        # profiler observes callbacks on different threads. A thread-local
        # timer produced invalid negative accounting in the retained first probe.
        import cProfile
        import pstats

        from search_platform.infrastructure.performance import current
        from search_platform.search import indexed

        original_run = indexed.run
        requests = 0
        every = int(os.environ.get("PHASE1_PROFILE_EVERY", "20"))
        assert 1 <= every <= 100

        @wraps(original_run)
        def profile_run(*args, **kwargs):
            nonlocal requests
            requests += 1
            if requests % every:
                return original_run(*args, **kwargs)
            sample = requests
            phases = current.get()
            if phases is not None:
                phases["phase1_cpu_profile_sample"] = sample
            profiler = cProfile.Profile(timer=time.process_time)
            cpu_start = time.process_time()
            try:
                return profiler.runcall(original_run, *args, **kwargs)
            finally:
                stats = pstats.Stats(profiler)
                observed_cpu_ms = (time.process_time() - cpu_start) * 1000
                top = sorted(stats.stats.items(), key=lambda pair: pair[1][2], reverse=True)[:30]
                LOG.info(
                    "phase1_cpu %s",
                    json.dumps(
                        {
                            "utc_ns": time.time_ns(),
                            "pid": os.getpid(),
                            "sample": sample,
                            "clock": "process_time; process-inclusive diagnostic",
                            "observed_process_cpu_ms": observed_cpu_ms,
                            "valid": stats.total_tt >= 0
                            and stats.total_tt * 1000 <= observed_cpu_ms * 1.25
                            and all(
                                value[2] >= 0 and value[3] >= 0 for value in stats.stats.values()
                            ),
                            "total_profiled_cpu_ms": stats.total_tt * 1000,
                            "functions": [
                                {
                                    "file": key[0],
                                    "line": key[1],
                                    "function": key[2],
                                    "calls": value[1],
                                    "own_cpu_ms": value[2] * 1000,
                                    "cumulative_cpu_ms": value[3] * 1000,
                                }
                                for key, value in top
                            ],
                        }
                    ),
                )

        indexed.run = profile_run

    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        async with original(app):
            LOG.info(
                "phase1_identity %s",
                json.dumps(
                    {
                        "pid": os.getpid(),
                        "slot": slot,
                        "pool": app.state.engine.pool.size(),
                        "overflow_limit": 0,
                        "versions": {
                            p: importlib.metadata.version(p)
                            for p in (
                                "sqlalchemy",
                                "psycopg",
                                "fastapi",
                                "starlette",
                                "anyio",
                                "httpx",
                                "uvicorn",
                            )
                        },
                    }
                ),
            )
            task = asyncio.create_task(heartbeat())
            gc_starts = {}

            def gc_observer(phase, info):
                generation = info["generation"]
                if phase == "start":
                    gc_starts[generation] = time.perf_counter()
                elif generation in gc_starts:
                    duration = (time.perf_counter() - gc_starts.pop(generation)) * 1000
                    if duration > 1:
                        LOG.info(
                            "phase1_gc %s",
                            json.dumps(
                                {
                                    "utc_ns": time.time_ns(),
                                    "pid": os.getpid(),
                                    "ms": duration,
                                    "generation": generation,
                                }
                            ),
                        )

            gc.callbacks.append(gc_observer)
            try:
                yield
            finally:
                gc.callbacks.remove(gc_observer)
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app.router.lifespan_context = lifespan
    if os.environ.get("PHASE1_LIGHT") != "true":
        app.add_middleware(Timeline)
    return app
