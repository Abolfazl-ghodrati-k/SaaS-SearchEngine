from alembic import context
from sqlalchemy import create_engine

from search_platform.configuration.settings import Settings

engine = create_engine(Settings().database_url.get_secret_value())
try:
    with engine.connect() as connection:
        # Serialize concurrent bootstrap migration runners on this database.
        connection.exec_driver_sql("SELECT pg_advisory_lock(710001)")
        connection.commit()
        try:
            context.configure(connection=connection, target_metadata=None)
            with context.begin_transaction():
                context.run_migrations()
        finally:
            connection.exec_driver_sql("SELECT pg_advisory_unlock(710001)")
            connection.commit()
finally:
    engine.dispose()
