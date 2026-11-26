from alembic import context
from sqlalchemy import Connection, create_engine

from search_platform.configuration.settings import Settings


def prepare_legacy_customer_upgrade(connection: Connection) -> bool:
    heads = context.get_context().get_current_heads()
    if heads not in (("0091",), ("0092",)):
        return False
    has_keys, has_rollouts, has_main_0091 = connection.exec_driver_sql("""
        SELECT to_regclass('platform.customer_api_key') IS NOT NULL,
               to_regclass('platform.customer_search_rollout') IS NOT NULL,
               to_regclass('platform.protected_identifier_previous_function') IS NOT NULL
    """).one()
    if not has_keys:
        return False
    if has_main_0091 or has_rollouts != (heads == ("0092",)):
        raise RuntimeError("Unexpected schema for the original customer-workflows revisions")
    if context.get_tag_argument() != "legacy-customer-workflows":
        raise RuntimeError(
            "Original customer-workflows schema detected. "
            "Use alembic upgrade head --tag legacy-customer-workflows."
        )

    # Both histories share 0090. Apply the missing main revisions while retaining
    # the already installed customer tables, functions, grants and records.
    connection.exec_driver_sql("UPDATE alembic_version SET version_num = '0090'")
    connection.info["legacy_customer_revision"] = heads[0]
    return True


engine = create_engine(Settings().database_url.get_secret_value())
try:
    with engine.connect() as connection:
        # Serialize concurrent bootstrap migration runners on this database.
        connection.exec_driver_sql("SELECT pg_advisory_lock(710001)")
        connection.commit()
        try:
            context.configure(connection=connection, target_metadata=None)
            with context.begin_transaction():
                legacy_customer_upgrade = prepare_legacy_customer_upgrade(connection)
                context.run_migrations()
                if legacy_customer_upgrade and (
                    context.get_context().get_current_heads() != (context.get_head_revision(),)
                    or not connection.exec_driver_sql(
                        "SELECT to_regclass('platform.protected_identifier_previous_function')"
                    ).scalar_one()
                ):
                    raise RuntimeError("The legacy customer-workflows upgrade must reach head")
        finally:
            connection.exec_driver_sql("SELECT pg_advisory_unlock(710001)")
            connection.commit()
finally:
    engine.dispose()
