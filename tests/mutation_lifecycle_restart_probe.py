"""Live PostgreSQL restart proof for tombstone and incarnation durability."""

import os
import sys

import httpx
from sqlalchemy import create_engine, text
from test_acceptance import body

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


def mutation(operation, accepted, event, title=None):
    value = body(
        event_id=event,
        operation=operation,
        incarnation=accepted["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": accepted["result"]["head_revision"],
            "expected_domain_revision": accepted["result"]["domain_revision"],
        },
    )
    if operation == "delete":
        value.pop("payload")
    else:
        value["payload"] = {"title": title}
    return value


def submit(token, payload):
    response = httpx.post(
        "http://api:8000/v1/canonical/mutations",
        json=payload,
        headers={"Authorization": "Bearer " + token},
        timeout=10,
    )
    assert response.status_code in (200, 202), response.text
    return response.json()


def main() -> None:
    mode, tenant = sys.argv[1:]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        if mode == "before":
            principal, version = provision(admin, tenant, "source")
            token = issue_token(settings, tenant, "source", principal, version)
            created = submit(token, body(event_id="restart-create"))
            deleted = submit(token, mutation("delete", created, "restart-delete"))
            recreated = submit(
                token, mutation("recreate", deleted, "restart-recreate", "After restart")
            )
            print(recreated["entity"]["incarnation"])
        else:
            token = token_for(admin, settings, tenant)
            with admin.connect() as connection:
                row = (
                    connection.execute(
                        text("""SELECT incarnation,incarnation_generation,head_revision,domain_revision,
                    deletion_head_revision,lifecycle,metadata FROM platform.canonical_item
                    WHERE tenant_id=:tenant AND item_id='same-item'"""),
                        {"tenant": tenant},
                    )
                    .mappings()
                    .one()
                )
                assert row["incarnation_generation"] == 2
                assert row["head_revision"] == 3 and row["domain_revision"] == 2
                assert row["deletion_head_revision"] == 2
                assert row["lifecycle"] == "unpublished"
                assert row["metadata"] == {"title": "After restart"}
                deleted_receipt = (
                    connection.execute(
                        text("""SELECT * FROM platform.mutation_receipt WHERE tenant_id=:tenant
                    AND event_id='restart-delete'"""),
                        {"tenant": tenant},
                    )
                    .mappings()
                    .one()
                )
            retry = submit(
                token,
                mutation(
                    "recreate",
                    {
                        "entity": {"incarnation": str(deleted_receipt["incarnation"])},
                        "result": {
                            "head_revision": deleted_receipt["head_revision"],
                            "domain_revision": deleted_receipt["domain_revision"],
                        },
                    },
                    "restart-recreate",
                    "After restart",
                ),
            )
            assert retry["duplicate"] is True
            assert retry["entity"]["incarnation"] == str(row["incarnation"])
            print("tombstone floor, new incarnation, receipt, and outbox survived restart")
    finally:
        admin.dispose()


if __name__ == "__main__":
    main()
