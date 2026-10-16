"""Log nested proof plans for a real application-role transaction using auto_explain."""

from common import admin_engine, load_state
from sqlalchemy import text


def main():
    customer = load_state()["customers"][0]
    engine = admin_engine()
    try:
        with engine.begin() as connection:
            connection.execute(text("LOAD 'auto_explain'"))
            for setting, value in [
                ("auto_explain.log_min_duration", "0"),
                ("auto_explain.log_analyze", "on"),
                ("auto_explain.log_buffers", "on"),
                ("auto_explain.log_nested_statements", "on"),
                ("auto_explain.log_timing", "off"),
            ]:
                connection.execute(text(f"SET LOCAL {setting}='{value}'"))
            connection.execute(text("SET LOCAL ROLE search_app"))
            assert connection.execute(
                text(
                    "SELECT platform.authenticate_source_context(:tenant,:source,:principal,:version)"
                ),
                {
                    "tenant": customer["tenant"],
                    "source": customer["source"],
                    "principal": customer["principal"],
                    "version": customer["credential_version"],
                },
            ).scalar_one()
            result = (
                connection.execute(
                    text(
                        "EXPLAIN (ANALYZE,BUFFERS) SELECT * FROM platform.catalog_candidate_payloads(:tenant,CAST(:items AS text[]))"
                    ),
                    {
                        "tenant": customer["tenant"],
                        "items": [f"PRD-{i:04d}" for i in range(1, 101)],
                    },
                )
                .scalars()
                .all()
            )
            print("\n".join(result))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
