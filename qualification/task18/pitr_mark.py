"""Write an acknowledged target and a later receipt for an actual WAL recovery drill."""

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from test_acceptance import body, post

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token
from search_platform.main import app


def main():
    tenant = json.loads(Path("/task18/restored.json").read_text())["tenant"]
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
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
        kept = post(f, body(event_id="pitr-kept", entity={"type": "item", "id": "pitr-kept"}))
        assert kept.status_code == 202, kept.text
        with admin.connect() as c:
            lsn = c.execute(text("SELECT pg_current_wal_flush_lsn()::text")).scalar_one()
        later = post(f, body(event_id="pitr-later", entity={"type": "item", "id": "pitr-later"}))
        assert later.status_code == 202, later.text
        with admin.connect() as c:
            c.execute(text("SELECT pg_switch_wal()"))
    result = {
        "tenant": tenant,
        "target_lsn": lsn,
        "kept_receipt": kept.json()["receipt_id"],
        "excluded_later_receipt": later.json()["receipt_id"],
    }
    Path("/task18/pitr.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)
    admin.dispose()


if __name__ == "__main__":
    main()
