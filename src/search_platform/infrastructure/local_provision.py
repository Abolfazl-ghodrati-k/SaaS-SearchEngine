"""Privileged workload provisioning and shared 15-minute access-token issuance.

The CLI provisions operator-managed sources with the local admin database URL.
Customer login reuses issue_token after validating self-service account credentials.
"""

import argparse
import hashlib
from datetime import datetime, timezone
from uuid import uuid4

import jwt
from sqlalchemy import Engine, create_engine, text

from search_platform.configuration.settings import Settings


def provision(
    engine: Engine, tenant: str, source: str, *, own_items: bool = True
) -> tuple[str, int]:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO platform.tenant (tenant_id,placement_bucket) VALUES (:tenant,0) "
                "ON CONFLICT (tenant_id) DO NOTHING"
            ),
            {"tenant": tenant},
        )
        connection.execute(
            text(
                "INSERT INTO platform.source_registration (tenant_id,source_id,principal_id) "
                "VALUES (:tenant,:source,:principal) ON CONFLICT (tenant_id,source_id) DO NOTHING"
            ),
            {"tenant": tenant, "source": source, "principal": str(uuid4())},
        )
        if own_items:
            existing_scope = connection.execute(
                text(
                    "SELECT scope_id FROM platform.ownership_scope WHERE tenant_id=:tenant AND source_id=:source AND entity_type='item' AND domain='metadata'"
                ),
                {"tenant": tenant, "source": source},
            ).scalar_one_or_none()
            if existing_scope is None:
                scope = (
                    "items"
                    if connection.execute(
                        text(
                            "SELECT 1 FROM platform.ownership_scope WHERE tenant_id=:tenant AND scope_id='items'"
                        ),
                        {"tenant": tenant},
                    ).scalar_one_or_none()
                    is None
                    else "items-" + hashlib.sha256(source.encode()).hexdigest()[:32]
                )
                connection.execute(
                    text(
                        "INSERT INTO platform.ownership_scope(tenant_id,source_id,scope_id) VALUES(:tenant,:source,:scope) ON CONFLICT DO NOTHING"
                    ),
                    {"tenant": tenant, "source": source, "scope": scope},
                )
        row = (
            connection.execute(
                text(
                    "SELECT principal_id,credential_version,active FROM platform.source_registration "
                    "WHERE tenant_id=:tenant AND source_id=:source"
                ),
                {"tenant": tenant, "source": source},
            )
            .mappings()
            .one()
        )
        if not row["active"]:
            raise ValueError("Source is inactive; explicit operator reactivation required")
        return str(row["principal_id"]), int(row["credential_version"])


def issue_token(settings: Settings, tenant: str, source: str, principal: str, version: int) -> str:
    now = int(datetime.now(timezone.utc).timestamp())
    return jwt.encode(
        {
            "iss": settings.auth_issuer,
            "aud": settings.auth_audience,
            "sub": principal,
            "tenant_id": tenant,
            "source_id": source,
            "credential_version": version,
            "iat": now,
            "nbf": now,
            "exp": now + 900,
        },
        settings.auth_signing_key.get_secret_value(),
        algorithm="HS256",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tenant")
    parser.add_argument("source")
    args = parser.parse_args()
    settings = Settings()
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        principal, version = provision(engine, args.tenant, args.source)
        print(issue_token(settings, args.tenant, args.source, principal, version))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
