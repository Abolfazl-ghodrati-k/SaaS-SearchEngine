"""Control a real writer interruption and prove retry without a false durable receipt."""

import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from test_acceptance import body, post
from test_profile_search import search

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token
from search_platform.main import app


def pause(point):
    print(point, flush=True)
    assert sys.stdin.readline().strip() == "continue"


def main():
    os.environ["DATABASE_URL"] = os.environ["DATABASE_URL"].replace("@primary:", "@standby-a:")
    admin = create_engine(os.environ["TEST_ADMIN_URL"].replace("@primary:", "@standby-a:"))
    tenant = json.loads(Path("/task18/restored.json").read_text())["tenant"]
    with admin.connect() as c:
        principal, version = c.execute(
            text(
                "SELECT principal_id,credential_version FROM platform.source_registration WHERE tenant_id=:t AND source_id='source'"
            ),
            {"t": tenant},
        ).one()
    token = issue_token(Settings(), tenant, "source", principal, version)
    with TestClient(app) as client:
        f = {"client": client, "tokens": [token]}
        query = {"q": "shared", "size": 4}
        baseline = search(f, query).json()
        event = "ha-database-" + uuid4().hex
        request = body(event_id=event, entity={"type": "item", "id": event})
        pause("HA_DATABASE_INTERRUPTION_READY")
        failed = post(f, request)
        assert failed.status_code == 503, failed.text
        response = search(f, query)
        assert response.status_code == 503, response.text
        pause("HA_DATABASE_RECONNECT_READY")
        with admin.connect() as c:
            assert (
                c.execute(
                    text(
                        "SELECT count(*) FROM platform.mutation_receipt WHERE tenant_id=:t AND event_id=:event"
                    ),
                    {"t": tenant, "event": event},
                ).scalar_one()
                == 0
            )
        accepted = post(f, request)
        assert accepted.status_code == 202, accepted.text
        assert post(f, request).status_code == 200
        assert search(f, query).json() == baseline
    admin.dispose()
    print(
        json.dumps(
            {
                "writer_interruption_search_fails_closed": True,
                "failed_write_has_no_receipt": True,
                "reconnect_retry_one_durable_receipt": True,
                "search_parity_after_reconnect": True,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
