"""Installed SQLAlchemy/Psycopg cursor interfaces; no performance claim."""

import json

import psycopg
import sqlalchemy
from common import load_state, token
from psycopg import ServerCursor
from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def main():
    settings = Settings()
    customer = load_state()["customers"][0]
    engine = build_engine(settings)
    claims = verify_bearer("Bearer " + token(customer), settings)
    report = {"sqlalchemy": sqlalchemy.__version__, "psycopg": psycopg.__version__}
    try:
        with authenticated_transaction(engine, claims, compact=True) as (connection, _):
            statement = text("SELECT n FROM generate_series(1,5000) n").execution_options(
                yield_per=100
            )
            with connection.execute(statement) as rows:
                report["statement_only_server_cursor"] = isinstance(rows.cursor, ServerCursor)
                report["statement_only_partition_sizes"] = [len(p) for p in rows.partitions()]
            with connection.execute(statement).yield_per(100) as rows:
                report["explicit_server_cursor"] = isinstance(rows.cursor, ServerCursor)
                report["explicit_partition_sizes"] = [len(p) for p in rows.partitions(100)]
            with connection.execute(text("SELECT 1")) as rows:
                report["subsequent_ordinary_server_cursor"] = isinstance(rows.cursor, ServerCursor)
                assert rows.scalar_one() == 1
        assert report["explicit_server_cursor"] is True
        assert report["explicit_partition_sizes"] == [100] * 50
        assert report["subsequent_ordinary_server_cursor"] is False
        print(json.dumps(report))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
