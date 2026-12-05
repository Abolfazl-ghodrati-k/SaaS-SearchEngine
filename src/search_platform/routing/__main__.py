"""Privileged source-scoped routing publication, rollback, report and privacy maintenance."""

import argparse
import json
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine

from search_platform.configuration.settings import Settings
from search_platform.measurement import store as measurement
from search_platform.routing import control
from search_platform.routing.contracts import Policy


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--source", required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    publication = actions.add_parser("publish")
    publication.add_argument("--policy", type=Path, required=True)
    publication.add_argument("--expected-revision", type=int, required=True)
    publication.add_argument("--reason", required=True)
    publication.add_argument("--actor")
    rollback = actions.add_parser("rollback")
    rollback.add_argument("--expected-revision", type=int, required=True)
    rollback.add_argument("--reason", required=True)
    rollback.add_argument("--actor")
    actions.add_parser("report")
    purge = actions.add_parser("purge")
    purge.add_argument("--limit", type=int, default=1000)
    deletion = actions.add_parser("delete-session")
    deletion.add_argument("--session", type=UUID, required=True)
    args = parser.parse_args()
    policy = None
    if args.action == "publish":
        if args.policy.stat().st_size > 16384:
            parser.error("Policy file exceeds 16 KiB")
        policy = Policy.model_validate_json(args.policy.read_bytes())
    engine = create_engine(
        Settings().database_url.get_secret_value(),
        connect_args={
            "connect_timeout": 5,
            "options": "-c statement_timeout=5000 -c lock_timeout=3000",
        },
    )
    try:
        with engine.begin() as connection:
            claims = control.operator_claims(connection, args.tenant, args.source)
            if args.action == "publish":
                assert policy is not None
                result = control.publish(
                    connection,
                    claims,
                    policy,
                    expected_revision=args.expected_revision,
                    reason=args.reason,
                    actor=args.actor,
                )
            elif args.action == "rollback":
                result = control.rollback(
                    connection,
                    claims,
                    expected_revision=args.expected_revision,
                    reason=args.reason,
                    actor=args.actor,
                )
            elif args.action == "delete-session":
                result = measurement.delete_session(connection, claims, args.session)
            elif args.action == "purge":
                result = control.purge(connection, claims, args.limit)
            else:
                result = control.report(connection, claims)
        print(json.dumps(result, sort_keys=True))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
