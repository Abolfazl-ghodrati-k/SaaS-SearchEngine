from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic
from typing import Any, TypeVar, cast

from opentelemetry.trace import SpanKind, StatusCode
from psycopg import Connection as DriverConnection
from psycopg import OperationalError
from psycopg.abc import PQGen
from sqlalchemy import Connection, Engine, create_engine, event, text
from sqlalchemy.engine import make_url

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.tracing import active
from search_platform.tenancy.context import TenantContext

SCHEMA_REVISION = "0061"
Result = TypeVar("Result")


class DeadlineConnection(DriverConnection[Any]):
    """Bound client waits even when a frozen server cannot run its timeout.

    Check within the driver's readiness generator on the calling thread. Closing
    a timed-out connection invalidates the pool entry and rolls back uncommitted
    work; commit response loss still uses ordinary immutable event-id retry.
    """

    def wait(self, gen: PQGen[Result], interval: float = 0.1) -> Result:
        deadline = monotonic() + 5.5

        def bounded() -> PQGen[Result]:
            try:
                state = next(gen)
                while True:
                    ready = yield state
                    if monotonic() >= deadline:
                        gen.close()
                        self.close()
                        raise OperationalError("Database client wait deadline exceeded")
                    state = gen.send(ready)
            except StopIteration as completed:
                return cast(Result, completed.value)

        return super().wait(bounded(), interval=min(interval, 0.1))


def build_engine(settings: Settings) -> Engine:
    conninfo = make_url(settings.database_url.get_secret_value()).set(drivername="postgresql")
    engine = create_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.database_pool_size,
        max_overflow=0,
        pool_pre_ping=True,
        pool_timeout=5,
        creator=lambda: DeadlineConnection.connect(
            conninfo.render_as_string(hide_password=False),
            connect_timeout=5,
            options="-c statement_timeout=5000",
        ),
    )

    @event.listens_for(engine, "before_cursor_execute")
    def before_sql(
        connection: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        runtime = active.get()
        if runtime is not None:
            operation = (
                statement.lstrip().split(None, 1)[0].upper() if statement.strip() else "OTHER"
            )
            if operation not in ("SELECT", "INSERT", "UPDATE", "DELETE", "WITH", "SET"):
                operation = "OTHER"
            context.search_trace_span = runtime.tracer.start_span(
                "db.query",
                kind=SpanKind.CLIENT,
                attributes={"db.system": "postgresql", "db.operation.name": operation},
            )

    @event.listens_for(engine, "after_cursor_execute")
    def after_sql(
        connection: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        span = getattr(context, "search_trace_span", None)
        if span is not None:
            span.end()
            context.search_trace_span = None

    @event.listens_for(engine, "handle_error")
    def failed_sql(context: Any) -> None:
        span = getattr(context.execution_context, "search_trace_span", None)
        if span is not None:
            span.set_status(StatusCode.ERROR)
            span.end()
            context.execution_context.search_trace_span = None

    return engine


def check_database(engine: Engine) -> None:
    with engine.connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        if revision != SCHEMA_REVISION:
            raise RuntimeError("Database migration required")


@contextmanager
def tenant_transaction(engine: Engine, tenant: TenantContext) -> Iterator[Connection]:
    """All future canonical state/receipt/journal/outbox writes share this transaction.

    SET LOCAL is cleared on commit/rollback, including pooled connection reuse.
    RLS is defense in depth; source/domain authorization is required in P1.1.
    """
    with engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.tenant_id', :tenant, true)"),
            {"tenant": tenant.tenant_id},
        )
        yield connection
