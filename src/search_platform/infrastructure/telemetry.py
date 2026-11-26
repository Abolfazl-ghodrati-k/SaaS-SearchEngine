"""Bounded per-process HTTP metrics and safe request tracing attributes."""

import json
import logging
import os
import resource
from hmac import compare_digest
from threading import Lock
from time import perf_counter, time_ns
from typing import Any

from fastapi import APIRouter, Request
from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from search_platform.infrastructure import query_diagnostics, slow_requests
from search_platform.infrastructure.performance import (
    framework_cursor,
    framework_step,
    measuring,
    partition,
    record,
    timeline,
)
from search_platform.infrastructure.tracing import using

BOUNDS = (5, 10, 25, 50, 100, 250, 500, 1000, 2000, 5000, 10000, 30000)
tracer = trace.get_tracer("search_platform.http")
logger = logging.getLogger("search_platform.requests")
router = APIRouter()


class HttpMetrics:
    def __init__(self, diagnostics_enabled: bool = False) -> None:
        self.lock = Lock()
        self.requests = self.inflight = self.max_inflight = 0
        self.statuses: dict[int, int] = {}
        self.histogram = [0] * (len(BOUNDS) + 1)
        self.diagnostics = query_diagnostics.Counters()
        self.query_output = query_diagnostics.Output(diagnostics_enabled)

    def start(self) -> None:
        with self.lock:
            self.requests += 1
            self.inflight += 1
            self.max_inflight = max(self.inflight, self.max_inflight)

    def complete(self, status: int, milliseconds: float) -> None:
        with self.lock:
            self.inflight -= 1
            self.statuses[status] = self.statuses.get(status, 0) + 1
            position = next(
                (i for i, upper in enumerate(BOUNDS) if milliseconds <= upper), len(BOUNDS)
            )
            self.histogram[position] += 1

    def snapshot(self) -> dict[str, Any]:
        usage = resource.getrusage(resource.RUSAGE_SELF)
        with self.lock:
            return {
                "scope": "one API process; aggregate all process/pod instances externally",
                "pid": os.getpid(),
                "requests": self.requests,
                "inflight": self.inflight,
                "max_inflight": self.max_inflight,
                "status_counts": dict(self.statuses),
                "latency_bucket_upper_ms": [*BOUNDS, "+Inf"],
                "latency_bucket_counts": list(self.histogram),
                "process": {
                    "cpu_user_seconds": usage.ru_utime,
                    "cpu_system_seconds": usage.ru_stime,
                    "rss_kib": usage.ru_maxrss,
                },
            }


class RequestTelemetry:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == "/metrics":
            await self.app(scope, receive, send)
            return
        start = perf_counter()  # earliest application middleware ingress; excludes Uvicorn
        metrics: HttpMetrics = scope["app"].state.http_metrics
        metrics.start()
        started_utc_ns = time_ns()
        status = 500

        async def observed_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            sending = framework_step("response_ready")
            if sending is None:
                sending = perf_counter()
            try:
                await send(message)
            finally:
                ended = perf_counter()
                record("response_send", sending, ended=ended)
                if framework_cursor.get() is not None:
                    framework_cursor.set(ended)

        async def observed_receive() -> Message:
            receiving = perf_counter()
            try:
                return await receive()
            finally:
                record("request_receive", receiving)

        runtime = getattr(scope["app"].state, "trace_runtime", None)
        request_tracer = tracer if runtime is None else runtime.tracer
        parent = next(
            (
                value.decode("ascii", errors="ignore")
                for key, value in scope["headers"]
                if key == b"traceparent" and len(value) == 55
            ),
            "",
        )
        parent_context = TraceContextTextMapPropagator().extract({"traceparent": parent})
        settings = scope["app"].state.settings
        threshold = settings.search_slow_request_ms
        diagnostic_route = scope["path"] in query_diagnostics.ROUTES
        slow_enabled = threshold > 0 and diagnostic_route
        with (
            query_diagnostics.capture(
                settings.performance_diagnostics and diagnostic_route
            ) as queries,
            slow_requests.capture(slow_enabled) as slow_trace,
            measuring(settings.performance_diagnostics or slow_enabled, start) as phases,
            using(runtime),
            request_tracer.start_as_current_span(
                "http.request",
                context=parent_context,
                record_exception=False,
                set_status_on_exception=False,
            ) as span,
        ):
            if queries is not None:
                queries.started = start
            try:
                await self.app(scope, observed_receive, observed_send)
            finally:
                completed = framework_step("response_complete")
                elapsed = ((perf_counter() if completed is None else completed) - start) * 1000
                metrics.complete(status, elapsed)
                route = getattr(scope.get("route"), "path", "/unmatched")
                method = (
                    scope["method"]
                    if scope["method"]
                    in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
                    else "OTHER"
                )
                request_id = scope.get("state", {}).get("request_id", "")
                if status >= 400:
                    span.set_status(trace.StatusCode.ERROR)
                span.set_attributes(
                    {
                        "http.request.method": method,
                        "http.route": route,
                        "http.response.status_code": status,
                        "request.id": request_id,
                    }
                )
                logger.info(
                    "http_request request_id=%s route=%s method=%s status=%s duration_ms=%.3f worker_pid=%s",
                    request_id,
                    route,
                    method,
                    status,
                    elapsed,
                    os.getpid(),
                )
                if slow_trace is not None and elapsed >= threshold:
                    slow_event = {
                        "request_id": request_id,
                        "operation": "release" if route.endswith("/release") else "search",
                        "method": method,
                        "status": status,
                        "http_ms": elapsed,
                        "phases": dict(phases or {}),
                        "sql": list(slow_trace.sql),
                        "sql_events_dropped": max(0, slow_trace.statements - 32),
                        "loop_lag_last_ms": scope["app"].state.slow_requests.loop_lag_ms,
                        "pressure": slow_requests.pressure(),
                    }
                    scope["app"].state.slow_requests.append(slow_event)
                    logger.info("slow_search %s", json.dumps(slow_event))
                if diagnostic_route:
                    metrics.diagnostics.complete(queries)
                if queries is not None:
                    query_event = {
                        **queries.snapshot(),
                        "request_id": request_id,
                        "route": route,
                        "method": method,
                        "status": status,
                        "http_ms": elapsed,
                        "phases": dict(phases or {}),
                    }
                    if metrics.query_output.directory is None:
                        logger.info("search_query_request %s", json.dumps(query_event))
                    else:
                        written = metrics.query_output.write(query_event)
                        logger.info(
                            "search_query_capture request_id=%s pid=%s written=%s",
                            request_id,
                            query_event["pid"],
                            written,
                        )
                if (
                    settings.performance_diagnostics
                    and phases is not None
                    and route in query_diagnostics.ROUTES
                ):
                    logger.info(
                        "search_phases %s",
                        json.dumps(
                            {
                                "request_id": request_id,
                                "route": route,
                                "status": status,
                                "http_ms": elapsed,
                                "started_utc_ns": started_utc_ns,
                                "worker_pid": os.getpid(),
                                "partition": partition(
                                    timeline.get() or [],
                                    elapsed,
                                    int(phases.get("timeline_dropped", 0)),
                                ),
                                "loop_samples": list(scope["app"].state.slow_requests.lag_samples),
                                "pressure": slow_requests.pressure(),
                                "timeline": timeline.get(),
                                **phases,
                            }
                        ),
                    )


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request) -> JSONResponse:
    secret = request.app.state.settings.telemetry_token
    supplied = request.headers.get("authorization", "")
    if (
        secret is None
        or len(supplied) > 4096
        or not compare_digest(
            supplied.encode("utf-8"), ("Bearer " + secret.get_secret_value()).encode("utf-8")
        )
    ):
        return JSONResponse({"error": "NOT_FOUND"}, status_code=404)
    value = request.app.state.http_metrics.snapshot()
    value["diagnostics"] = request.app.state.http_metrics.diagnostics.snapshot(
        request.app.state.settings.performance_diagnostics
    )
    value["diagnostics"]["output"] = request.app.state.http_metrics.query_output.snapshot()
    return JSONResponse(value)
