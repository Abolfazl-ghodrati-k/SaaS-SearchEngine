from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.tenancy.context import TenantContext

SCHEMA_REVISION = "0017"


def build_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_size=5,
        max_overflow=0,
        pool_pre_ping=True,
        pool_timeout=5,
        connect_args={"connect_timeout": 5, "options": "-c statement_timeout=5000"},
    )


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
