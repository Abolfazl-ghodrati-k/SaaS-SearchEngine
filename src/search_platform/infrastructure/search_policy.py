"""Operator-only shared search budget policy; never use the runtime role."""

import argparse
import json

from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("global-rate", "tenant-rate", "global-capacity", "tenant-capacity"):
        parser.add_argument("--" + name, type=int, required=True)
    args = parser.parse_args()
    engine = build_engine(Settings())
    try:
        with engine.begin() as connection:
            row = (
                connection.execute(
                    text("""UPDATE platform.search_budget_policy SET global_rate=:global_rate,
                tenant_rate=:tenant_rate,global_capacity=:global_capacity,
                tenant_capacity=:tenant_capacity,tokens=least(tokens,:global_rate)
                WHERE singleton RETURNING global_rate,tenant_rate,global_capacity,tenant_capacity"""),
                    vars(args),
                )
                .mappings()
                .one()
            )
            print(json.dumps(dict(row)))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
