"""Live-process proof using the fixture REST server and public Core HTTP APIs."""

import os
import sys
import tempfile
import time
from multiprocessing import get_context
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.connectors.unversioned_rest.clients import (
    PublicPlatformClient,
    RestSourceClient,
)
from search_platform.connectors.unversioned_rest.models import Webhook
from search_platform.connectors.unversioned_rest.service import Connector
from search_platform.connectors.unversioned_rest.store import Store
from search_platform.infrastructure.local_provision import issue_token, provision


def control(method: str, path: str, payload=None):
    response = httpx.request(method, "http://fixture-source:8010" + path, json=payload, timeout=10)
    response.raise_for_status()
    return response.json()


def worker_once(tenant: str, token: str, database: str) -> None:
    connector = Connector(
        tenant,
        "source",
        RestSourceClient("http://fixture-source:8010"),
        PublicPlatformClient("http://api:8000", token),
        Store(Path(database)),
    )
    assert connector.run_once() == "complete"


def main() -> None:
    tenant = sys.argv[1]
    settings = Settings()
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    principal, version = provision(admin, tenant, "source")
    token = issue_token(settings, tenant, "source", principal, version)
    database = Path(tempfile.gettempdir()) / f"{tenant}.sqlite"
    connector = Connector(
        tenant,
        "source",
        RestSourceClient("http://fixture-source:8010"),
        PublicPlatformClient("http://api:8000", token),
        Store(database),
    )
    try:
        control("PUT", "/control/items/live", {"title": "A", "active": True, "event_id": "a"})
        control("PUT", "/control/items/live", {"title": "B", "active": True, "event_id": "b"})
        connector.receive(Webhook(event_id="b", item_id="live"))
        connector.receive(Webhook(event_id="a", item_id="live"))
        assert connector.run_once() == connector.run_once() == "complete"

        for number in range(2):
            item_id = f"parallel-{number}"
            control(
                "PUT",
                f"/control/items/{item_id}",
                {"title": item_id, "active": False, "event_id": item_id},
            )
            connector.receive(Webhook(event_id=item_id, item_id=item_id))
        processes = [
            get_context("spawn").Process(target=worker_once, args=(tenant, token, str(database)))
            for _ in range(2)
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(20)
            assert process.exitcode == 0

        control("POST", "/control/failures/1")
        connector.receive(Webhook(event_id="outage", item_id="live"))
        assert connector.run_once() == "retry"
        connector.store.make_due(tenant, "outage")
        assert connector.run_once() == "complete"

        control(
            "PUT", "/control/items/live", {"title": "hidden", "active": False, "event_id": "hide"}
        )
        connector.receive(Webhook(event_id="hide", item_id="live"))
        connector.run_once()
        connector.store.clear_cache()
        connector = Connector(
            tenant,
            "source",
            RestSourceClient("http://fixture-source:8010"),
            PublicPlatformClient("http://api:8000", token),
            Store(database),
        )
        control(
            "PUT", "/control/items/live", {"title": "shown", "active": True, "event_id": "show"}
        )
        connector.receive(Webhook(event_id="show", item_id="live"))
        connector.run_once()

        control("DELETE", "/control/items/live?event_id=dropped&emit=false")
        applied = connector.reconcile("live-empty")
        assert applied["status"] == "pending"
        for _ in range(30):
            status = connector.platform.snapshot_apply("live-empty")
            if status["status"] == "applied":
                break
            time.sleep(0.2)
        else:
            raise AssertionError("empty reconciliation did not apply")
        current = connector.platform.entity("live")
        assert current is not None and current["lifecycle"] == "tombstoned"

        control(
            "PUT", "/control/items/live", {"title": "reborn", "active": True, "event_id": "reborn"}
        )
        connector.receive(Webhook(event_id="reborn", item_id="live"))
        connector.run_once()
        current = connector.platform.entity("live")
        assert current is not None and current["lifecycle"] == "active"
        print("live unordered/two-worker/outage/restart/empty/recreate connector sequence verified")
    finally:
        with admin.begin() as connection:
            for table in ("snapshot_apply", "snapshot_item", "snapshot_chunk", "snapshot"):
                connection.execute(
                    text(f"DELETE FROM platform.{table} WHERE tenant_id=:tenant"),
                    {"tenant": tenant},
                )
        admin.dispose()
        database.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
