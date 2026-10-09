"""Pause at externally controlled local failure boundaries and verify real authority."""

import json
import os
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient
from restore_fixture import inventory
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
    fixture = json.loads(Path("/task18/restored.json").read_text())
    tenant = fixture["tenant"]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    with admin.connect() as c:
        principal, version = c.execute(
            text(
                "SELECT principal_id,credential_version FROM platform.source_registration WHERE tenant_id=:t AND source_id='source'"
            ),
            {"t": tenant},
        ).one()
        expected = inventory(c, tenant)
    token = issue_token(settings, tenant, "source", principal, version)
    f = {"tokens": [token, token]}
    with TestClient(app) as client:
        f["client"] = client
        query = {
            "q": "shared",
            "size": 4,
            "grouping": "canonical_group",
            "facets": ["brand", "group"],
        }
        baseline = search(f, query).json()
        assert baseline["item_total"] == 3 and baseline["group_total"] == 2
        accepted = post(
            f,
            body(
                event_id="ha-synchronous",
                entity={"type": "item", "id": "ha-synchronous"},
                payload={"title": "Synchronous durable canonical"},
            ),
        )
        assert accepted.status_code == 202, accepted.text
        receipt = accepted.json()["receipt_id"]
        pause("HA_SYNCHRONOUS_COMMIT_READY")
        # Controller fences the old primary and promotes the caught-up synchronous standby.
    admin.dispose()
    promoted = os.environ["TEST_ADMIN_URL"].replace("@primary:", "@standby-a:")
    admin = create_engine(promoted)
    with admin.connect() as c:
        assert not c.execute(text("SELECT pg_is_in_recovery()")).scalar_one()
        restored = inventory(c, tenant)
        for table, value in expected.items():
            if table not in (
                "canonical_item",
                "mutation_receipt",
                "mutation_journal",
                "outbox",
                "ownership_scope",
            ):
                assert restored[table] == value, (table, "failover inventory changed")
        assert c.execute(
            text(
                "SELECT receipt_id FROM platform.mutation_receipt WHERE tenant_id=:t AND event_id='ha-synchronous'"
            ),
            {"t": tenant},
        ).scalar_one().hex == receipt.replace("-", "")
    os.environ["DATABASE_URL"] = os.environ["DATABASE_URL"].replace("@primary:", "@standby-a:")
    with TestClient(app) as client:
        f["client"] = client
        assert search(f, query).json() == baseline
        pause("HA_ENGINE_NODE_LOSS_READY")
        degraded = search(f, query)
        assert degraded.status_code == 200 and degraded.json() == baseline, degraded.text
        pause("HA_ENGINE_QUORUM_RESTORE_READY")
        assert search(f, query).json() == baseline
        pause("HA_ENGINE_INTERRUPTION_READY")
        unavailable = search(f, query)
        assert unavailable.status_code == 503, unavailable.text
        # Engine failure never turns into a successful empty result; canonical writes remain durable.
        accepted = post(
            f, body(event_id="ha-engine-down", entity={"type": "item", "id": "ha-engine-down"})
        )
        assert accepted.status_code == 202, accepted.text
        pause("HA_ENGINE_RESTART_READY")
        for _ in range(60):
            response = search(f, query)
            if response.status_code == 200:
                break
            time.sleep(0.5)
        assert response.status_code == 200 and response.json() == baseline, response.text
    admin.dispose()
    print(
        json.dumps(
            {
                "synchronous_receipt_survived_fenced_failover": True,
                "configuration_generation_recovery_inventory_preserved": True,
                "replica_node_loss_search_parity": True,
                "engine_interruption_fails_closed": True,
                "canonical_writes_during_engine_outage": True,
                "restart_search_parity": True,
                "scope": "isolated local process/node simulation; not physical zone/provider qualification",
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
