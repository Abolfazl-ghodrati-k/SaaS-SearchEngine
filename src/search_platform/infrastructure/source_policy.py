"""Privileged source policy configuration; no public control or token minting."""

import argparse

from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tenant")
    parser.add_argument("source")
    parser.add_argument("--admitted", choices=("yes", "no"))
    parser.add_argument("--reason", default="operator rollout")
    parser.add_argument(
        "--entity",
        choices=("item", "brand", "model", "category", "taxonomy", "group", "offer", "inventory"),
        default="item",
    )
    parser.add_argument("--ordering", choices=("platform_cas", "native"))
    parser.add_argument("--priority", type=int, default=0)
    args = parser.parse_args()
    engine = create_engine(Settings().database_url.get_secret_value())
    try:
        with engine.begin() as connection:
            values = {
                "tenant": args.tenant,
                "source": args.source,
                "admitted": args.admitted == "yes",
                "reason": args.reason,
                "kind": args.entity,
                "mode": args.ordering,
                "priority": args.priority,
            }
            if args.admitted is not None:
                connection.execute(
                    text("""INSERT INTO platform.source_search_policy(tenant_id,source_id,admitted,reason)
                  VALUES(:tenant,:source,:admitted,:reason) ON CONFLICT(tenant_id,source_id) DO UPDATE SET
                  admitted=excluded.admitted,reason=excluded.reason,updated_at=clock_timestamp()"""),
                    values,
                )
            if args.ordering is not None:
                connection.execute(
                    text("""INSERT INTO platform.catalog_ordering(tenant_id,source_id,entity_type,mode,priority)
                  VALUES(:tenant,:source,:kind,:mode,:priority) ON CONFLICT(tenant_id,source_id,entity_type) DO UPDATE SET mode=excluded.mode,priority=excluded.priority"""),
                    values,
                )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
