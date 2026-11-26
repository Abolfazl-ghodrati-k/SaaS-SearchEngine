from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic, perf_counter
from typing import Any, TypeVar, cast

from opentelemetry.trace import SpanKind, StatusCode
from psycopg import Connection as DriverConnection
from psycopg import OperationalError
from psycopg.abc import PQGen
from psycopg.types.json import set_json_loads
from pydantic_core import from_json
from sqlalchemy import Connection, Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import ConnectionPoolEntry, QueuePool

from search_platform.configuration.settings import Settings
from search_platform.infrastructure import query_diagnostics, slow_requests
from search_platform.infrastructure.performance import current, record, sql_category, timed
from search_platform.infrastructure.performance import event as performance_event
from search_platform.infrastructure.tracing import active
from search_platform.tenancy.context import TenantContext

<<<<<<< Updated upstream
SCHEMA_REVISION = "0101"
=======
SCHEMA_REVISION = "0099"
>>>>>>> Stashed changes
Result = TypeVar("Result")


class DiagnosticQueuePool(QueuePool):
    """Time every pool acquisition, including callers using Engine.begin()."""

    def _do_get(self) -> ConnectionPoolEntry:
        trace = query_diagnostics.current.get()
        if trace is None:
            return super()._do_get()
        started = perf_counter()
        failed = True
        backend = None
        try:
            entry = super()._do_get()
            connection = entry.dbapi_connection
            if connection is not None:
                backend = connection.info.backend_pid
            failed = False
            return entry
        finally:
            trace.append("pool_acquire", started, backend, failed=failed)


class DeadlineConnection(DriverConnection[Any]):
    """Bound client waits even when a frozen server cannot run its timeout.

    Check within the driver's readiness generator on the calling thread. Closing
    a timed-out connection invalidates the pool entry and rolls back uncommitted
    work; commit response loss still uses ordinary immutable event-id retry.
    """

    @timed("dbapi_wait")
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

    @timed("dbapi_commit")
    def commit(self) -> None:
        super().commit()

    @timed("dbapi_rollback")
    def rollback(self) -> None:
        super().rollback()


class DiagnosticDeadlineConnection(DeadlineConnection):
    """Installed only in explicitly enabled diagnostic engines."""

    def commit(self) -> None:
        trace = query_diagnostics.current.get()
        if trace is None:
            super().commit()
            return
        started = perf_counter()
        backend = self.info.backend_pid
        failed = True
        try:
            super().commit()
            failed = False
        finally:
            trace.append("commit", started, backend, failed=failed)
            trace.active_transactions.pop(backend, None)

    def rollback(self) -> None:
        trace = query_diagnostics.current.get()
        if trace is None:
            super().rollback()
            return
        started = perf_counter()
        backend = self.info.backend_pid
        failed = True
        try:
            super().rollback()
            failed = False
        finally:
            trace.append("rollback", started, backend, failed=failed)
            trace.active_transactions.pop(backend, None)


def build_engine(settings: Settings) -> Engine:
    conninfo = make_url(settings.database_url.get_secret_value()).set(drivername="postgresql")
    diagnostic_enabled = settings.performance_diagnostics

    def connect() -> DeadlineConnection:
        driver_class = DiagnosticDeadlineConnection if diagnostic_enabled else DeadlineConnection
        connection = driver_class.connect(
            conninfo.render_as_string(hide_password=False),
            connect_timeout=5,
            options="-c statement_timeout=5000",
        )
        # PostgreSQL emits complete, valid JSON. Keep adaptation local to this
        # connection; canonical serialization and persisted hashes are unchanged.
        set_json_loads(from_json, connection)
        return connection

    engine = create_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.database_pool_size,
        max_overflow=0,
        pool_pre_ping=True,
        pool_timeout=5,
        poolclass=DiagnosticQueuePool if diagnostic_enabled else QueuePool,
        creator=connect,
    )

    setattr(engine.dialect, "do_ping", timed("pool_pre_ping")(engine.dialect.do_ping))

    @event.listens_for(engine, "checkout")
    def checked_out(dbapi_connection: Any, entry: Any, proxy: Any) -> None:
        diagnostic = query_diagnostics.current.get() if diagnostic_enabled else None
        if diagnostic is not None:
            entry.record_info["search_query_hold"] = (
                perf_counter(),
                diagnostic,
                dbapi_connection.info.backend_pid,
            )
        values = current.get()
        if values is not None:
            performance_event(
                "sql_backend", perf_counter(), backend_pid=dbapi_connection.info.backend_pid
            )
            entry.record_info["search_performance_hold"] = (perf_counter(), values)
            values["db_connections_active"] = values.get("db_connections_active", 0) + 1
            pool = cast(QueuePool, engine.pool)
            values["pool_size"] = pool.size()
            values["pool_overflow"] = max(0, pool.overflow())
            values["pool_overflow_limit"] = 0
            values["pool_checked_out_peak"] = max(
                values.get("pool_checked_out_peak", 0), pool.checkedout()
            )

    @event.listens_for(engine, "checkin")
    def checked_in(dbapi_connection: Any, entry: Any) -> None:
        diagnostic_hold = entry.record_info.pop("search_query_hold", None)
        if diagnostic_hold is not None:
            started, diagnostic, backend = diagnostic_hold
            diagnostic.append("connection_hold", started, backend)
        held = entry.record_info.pop("search_performance_hold", None)
        if held is not None:
            started, values = held
            values["connection_hold_ms"] = (
                values.get("connection_hold_ms", 0) + (perf_counter() - started) * 1000
            )
            values["connection_hold_count"] = values.get("connection_hold_count", 0) + 1
            values["db_connections_active"] -= 1

    @event.listens_for(engine, "begin")
    def transaction_began(connection: Connection) -> None:
        diagnostic = query_diagnostics.current.get() if diagnostic_enabled else None
        if diagnostic is not None:
            driver = connection.connection.driver_connection
            diagnostic.begin(None if driver is None else driver.info.backend_pid)

    @event.listens_for(engine, "before_cursor_execute")
    def before_sql(
        connection: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        if current.get() is not None or (
            diagnostic_enabled and query_diagnostics.current.get() is not None
        ):
            context.performance_backend_pid = cursor.connection.info.backend_pid
            context.performance_sql_start = perf_counter()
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
        finished = perf_counter() if diagnostic_enabled else None
        started = getattr(context, "performance_sql_start", None)
        if started is not None:
            record("sql", started)
            record(sql_category(statement), started)
            if slow_requests.current.get() is not None:
                slow_requests.sql(statement, started, cursor.connection.info.backend_pid)
            diagnostic = query_diagnostics.current.get() if diagnostic_enabled else None
            if diagnostic is not None:
                diagnostic.sql(
                    statement, started, cursor.connection.info.backend_pid, False, finished=finished
                )
            context.performance_sql_start = None
        span = getattr(context, "search_trace_span", None)
        if span is not None:
            span.end()
            context.search_trace_span = None

    @event.listens_for(engine, "handle_error")
    def failed_sql(context: Any) -> None:
        finished = perf_counter() if diagnostic_enabled else None
        started = getattr(context.execution_context, "performance_sql_start", None)
        if started is not None:
            record("sql", started)
            record("sql.failed", started)
            backend = getattr(context.execution_context, "performance_backend_pid", None)
            if slow_requests.current.get() is not None:
                slow_requests.sql(context.statement or "", started, backend)
            diagnostic = query_diagnostics.current.get() if diagnostic_enabled else None
            if diagnostic is not None:
                diagnostic.sql(context.statement or "", started, backend, True, finished=finished)
            context.execution_context.performance_sql_start = None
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
