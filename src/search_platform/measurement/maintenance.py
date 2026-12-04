"""Run one bounded, privileged measurement-retention cleanup batch."""

import argparse
import json
from time import time

from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.measurement.store import purge
from search_platform.tenancy.authentication import Claims


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()
    if not 1 <= args.limit <= 1000:
        parser.error("--limit must be 1..1000")
    engine = create_engine(Settings().database_url.get_secret_value())
    try:
        with engine.begin() as connection:
            privileged = connection.execute(
                text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user")
            ).scalar_one()
            if not privileged:
                raise ValueError("Measurement maintenance requires the privileged operator role")
            source = (
                connection.execute(
                    text("""SELECT principal_id,credential_version FROM platform.source_registration
                  WHERE tenant_id=:tenant AND source_id=:source"""),
                    {"tenant": args.tenant, "source": args.source},
                )
                .mappings()
                .one_or_none()
            )
            if source is None:
                raise ValueError("Measurement source is unregistered")
            now = int(time())
            claims = Claims(
                sub=source["principal_id"],
                tenant_id=args.tenant,
                source_id=args.source,
                credential_version=source["credential_version"],
                iat=now,
                nbf=now,
                exp=now + 900,
            )
            connection.execute(
                text("""SELECT set_config('app.tenant_id',:tenant,true),
                  set_config('app.source_id',:source,true)"""),
                {"tenant": args.tenant, "source": args.source},
            )
            outcome = purge(connection, claims, args.limit)
        print(json.dumps(outcome, sort_keys=True))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
