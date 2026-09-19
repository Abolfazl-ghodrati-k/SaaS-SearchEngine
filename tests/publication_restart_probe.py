"""Live PostgreSQL restart proof for committed publication state."""

import os
import sys

import httpx
from sqlalchemy import create_engine, text
from test_acceptance import body
from test_publication import publication_body

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token, provision


def token_for(admin, settings, tenant):
    with admin.connect() as connection:
        row = connection.execute(
            text("""SELECT principal_id,credential_version FROM platform.source_registration
            WHERE tenant_id=:tenant AND source_id='source'"""),
            {"tenant": tenant},
        ).one()
    return issue_token(settings, tenant, "source", row.principal_id, row.credential_version)


def main() -> None:
    mode, tenant = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        if mode == "before":
            principal, version = provision(admin, tenant, "source")
            token = issue_token(settings, tenant, "source", principal, version)
            staged = httpx.post(
                "http://api:8000/v1/canonical/mutations",
                json=body(
                    event_id="publication-restart-stage",
                    entity={"type": "item", "id": "publication-restart-item"},
                    payload={"title": "Publication restart catalog"},
                ),
                headers={"Authorization": "Bearer " + token},
                timeout=10,
            )
            assert staged.status_code == 202, staged.text
            published = httpx.post(
                "http://api:8000/v1/publications",
                json=publication_body(
                    ["publication-restart-item"], publication_id="publication-restart"
                ),
                headers={"Authorization": "Bearer " + token},
                timeout=10,
            )
            assert published.status_code == 202, published.text
            print(published.json()["publication_id"])
        else:
            token = token_for(admin, settings, tenant)
            retry = httpx.post(
                "http://api:8000/v1/publications",
                json=publication_body(
                    ["publication-restart-item"], publication_id="publication-restart"
                ),
                headers={"Authorization": "Bearer " + token},
                timeout=10,
            )
            assert retry.status_code == 200, retry.text
            assert retry.json()["duplicate"] is True
            with admin.connect() as connection:
                canonical = connection.execute(
                    text("""SELECT lifecycle,head_revision FROM platform.canonical_item
                    WHERE tenant_id=:tenant AND item_id='publication-restart-item'"""),
                    {"tenant": tenant},
                ).one()
                assert canonical == ("active", 2)
                assert (
                    connection.execute(
                        text("SELECT count(*) FROM platform.publication WHERE tenant_id=:tenant"),
                        {"tenant": tenant},
                    ).scalar_one()
                    == 1
                )
                assert (
                    connection.execute(
                        text("""SELECT count(*) FROM platform.outbox WHERE tenant_id=:tenant
                    AND publication_id='publication-restart'"""),
                        {"tenant": tenant},
                    ).scalar_one()
                    == 1
                )
            print("publication, active revision, and durable work survived PostgreSQL restart")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
