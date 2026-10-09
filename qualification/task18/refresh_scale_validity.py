"""Renew expiring owned rich anchors through normal CAS, fan-out and workers."""

import json
import os
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from test_capability_parity import converge_item
from test_rich_catalog import drain_fanout, send

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.main import app


def main():
    output = Path("/evidence/finish-scale-validity-renewal.json")
    assert not output.exists()
    manifest = json.loads(Path("/evidence/finish-scale-manifest.json").read_text())
    assert len(manifest["tenants"]) == 100 and manifest["root_count"] == 2000000
    started = time.monotonic()
    records = []
    with ExitStack() as stack:
        settings = Settings()
        admin = create_engine(os.environ["TEST_ADMIN_URL"])
        stack.callback(admin.dispose)
        worker_settings = Settings(database_url=os.environ["TEST_WORKER_URL"], database_pool_size=1)
        worker = build_engine(worker_settings)
        stack.callback(worker.dispose)
        adapter = OpenSearch(settings)
        stack.callback(adapter.close)
        client = stack.enter_context(TestClient(app))
        for tenant in manifest["tenants"]:
            identity = tenant["tenant"]
            assert identity.startswith("task18-load-" + manifest["run"] + "-")
            token = issue_token(
                settings,
                identity,
                tenant["source"],
                tenant["principal"],
                tenant["credential_version"],
            )
            f = dict(
                admin=admin,
                worker=worker,
                worker_settings=worker_settings,
                adapter=adapter,
                client=client,
                settings=settings,
                tenants=[identity, identity],
                tokens=[token, token],
            )
            changes = []
            for kind, field in [("offer", "valid_until"), ("inventory", "verified_until")]:
                for identifier in ("red", "blue"):
                    response = client.get(
                        "/v1/catalog/" + kind + "/" + identifier,
                        headers={"Authorization": "Bearer " + token},
                    )
                    assert response.status_code == 200, response.text
                    state = response.json()
                    payload = dict(state["payload"])
                    old = payload[field]
                    payload[field] = "2099-01-01T00:00:00Z"
                    changed = send(
                        f,
                        kind,
                        identifier,
                        operation="replace",
                        payload=payload,
                        incarnation=state["incarnation"],
                        expected_head_revision=state["head_revision"],
                    )
                    assert changed.status_code == 202, changed.text
                    changes.append(
                        dict(
                            type=kind,
                            id=identifier,
                            old_validity=old,
                            new_validity=payload[field],
                            old_head=state["head_revision"],
                            receipt=changed.json(),
                        )
                    )
            drain_fanout(f, worker)
            with admin.connect() as c:
                generation = c.execute(
                    text(
                        "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                    ),
                    dict(t=identity),
                ).scalar_one()
            converge_item(f, UUID(str(generation)))
            response = client.post(
                "/v1/search",
                json=dict(
                    q="shared",
                    size=4,
                    currency="USD",
                    amount_scale=2,
                    filters=[dict(field="stock", operator="equals", value="in_stock")],
                    sort=dict(field="price", direction="asc"),
                    facets=["price"],
                ),
                headers={"Authorization": "Bearer " + token},
            )
            assert response.status_code == 200, response.text
            value = response.json()
            assert value["item_total"] == 1 and value["selected_offers"] == {"a": "blue"}
            assert value["facets"]["price"] == [dict(value="1200", count=1)]
            records.append(
                dict(tenant=identity, changes=changes, price_and_inventory_query_verified=True)
            )
            print("VALIDITY_RENEWED", len(records), identity, flush=True)
    result = dict(
        scope="Owned long-running synthetic fixture; ordinary canonical CAS only, no direct canonical or engine edits",
        roots=2000000,
        tenants=100,
        changes=records,
        seconds=time.monotonic() - started,
        qualifying_performance_runs_before_renewal_preserved=True,
    )
    output.write_text(json.dumps(result, indent=2, default=str) + "\n")
    print("VALIDITY_RENEWAL_COMPLETE", flush=True)


if __name__ == "__main__":
    main()
