"""Bounded OTLP export with payload-free spans and process-local lifecycle."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from typing import Any, Callable, ParamSpec, TypeVar, cast

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON, Decision, TraceIdRatioBased
from opentelemetry.trace import StatusCode

from search_platform.configuration.settings import Settings


class ExportRedaction(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = "Trace exporter failed; bounded export attempt completed"
        record.args = ()
        record.exc_info = None
        record.exc_text = None
        return True


logging.getLogger("opentelemetry.exporter.otlp.proto.http.trace_exporter").addFilter(
    ExportRedaction()
)

P = ParamSpec("P")
T = TypeVar("T")


class RetainedSampling(SpanProcessor):
    """Sample normal trace IDs consistently; retain failures and transitions."""

    def __init__(self, batch: BatchSpanProcessor, ratio: float) -> None:
        self.batch = batch
        self.sampler = TraceIdRatioBased(ratio)

    def on_start(self, span: Span, parent_context: Any = None) -> None:
        pass

    def on_end(self, span: ReadableSpan) -> None:
        attributes = span.attributes or {}
        http_status = attributes.get("http.response.status_code")
        context = span.context
        if context is not None and (
            span.status.status_code == StatusCode.ERROR
            or (isinstance(http_status, int) and http_status >= 400)
            or attributes.get("workflow.transition") is True
            or self.sampler.should_sample(None, context.trace_id, span.name or "workflow").decision
            == Decision.RECORD_AND_SAMPLE
        ):
            self.batch.on_end(span)

    def shutdown(self) -> None:
        cast(SpanProcessor, self.batch).shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self.batch.force_flush(timeout_millis)


@dataclass
class Runtime:
    provider: TracerProvider
    tracer: trace.Tracer

    def close(self) -> None:
        self.provider.force_flush(timeout_millis=3000)
        self.provider.shutdown()


active: ContextVar[Runtime | None] = ContextVar("search_trace_runtime", default=None)


def configure(settings: Settings, role: str) -> Runtime | None:
    if settings.telemetry_endpoint is None:
        return None
    headers = (
        {"Authorization": "Bearer " + settings.telemetry_export_token.get_secret_value()}
        if settings.telemetry_export_token is not None
        else {}
    )
    exporter = OTLPSpanExporter(endpoint=settings.telemetry_endpoint, headers=headers, timeout=2)
    provider = TracerProvider(
        resource=Resource.create({"service.name": "search-platform", "service.role": role}),
        shutdown_on_exit=False,
        sampler=ALWAYS_ON,
    )
    provider.add_span_processor(
        RetainedSampling(
            BatchSpanProcessor(
                exporter,
                max_queue_size=512,
                max_export_batch_size=64,
                schedule_delay_millis=1000,
                export_timeout_millis=2000,
            ),
            settings.telemetry_sample_ratio,
        )
    )
    return Runtime(provider, provider.get_tracer("search_platform"))


@contextmanager
def using(runtime: Runtime | None) -> Iterator[None]:
    token = active.set(runtime)
    try:
        yield
    finally:
        active.reset(token)


def workflow(name: str, *, transition: bool = False) -> Callable[[Callable[P, T]], Callable[P, T]]:
    def decorate(function: Callable[P, T]) -> Callable[P, T]:
        @wraps(function)
        def measured(*args: P.args, **kwargs: P.kwargs) -> T:
            runtime = active.get()
            if runtime is None:
                return function(*args, **kwargs)
            with runtime.tracer.start_as_current_span(
                name, record_exception=False, set_status_on_exception=False
            ) as span:
                span.set_attribute("workflow.transition", transition)
                for candidate in args[1:3]:
                    for key in (
                        "tenant_id",
                        "source_id",
                        "work_id",
                        "receipt_id",
                        "item_id",
                        "incarnation",
                        "canonical_revision",
                        "projection_revision",
                        "target_head_revision",
                        "generation_id",
                    ):
                        value = (
                            candidate.get(key)
                            if isinstance(candidate, dict)
                            else getattr(candidate, key, None)
                        )
                        if value is not None:
                            span.set_attribute("workflow." + key, str(value)[:128])
                try:
                    value = function(*args, **kwargs)
                    if value is False:
                        span.set_status(StatusCode.ERROR)
                    return value
                except BaseException:
                    span.set_status(StatusCode.ERROR)
                    raise

        return measured

    return decorate
