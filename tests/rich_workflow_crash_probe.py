"""A real disposable process paused at durable Task 18 boundaries."""

import json
import sys
import time

from search_platform.catalog.worker import claim, process
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.ingestion import bulk, objects
from search_platform.snapshot.atomic import publish
from search_platform.tenancy.authentication import verify_bearer


def main() -> None:
    value = json.loads(sys.stdin.readline())
    settings = Settings()
    engine = build_engine(settings)
    claims = verify_bearer("Bearer " + value["token"], settings)

    def checkpoint(point: str) -> None:
        if point == value["point"]:
            print("CHECKPOINT", flush=True)
            while True:
                time.sleep(1)

    if value["mode"] in ("export", "rest", "webhook"):
        from pathlib import Path

        import httpx
        from fastapi.testclient import TestClient

        from search_platform.connectors.catalog_connectors import (
            ExportConnector,
            PlatformClient,
            RestWebhookConnector,
        )
        from search_platform.main import app

        with TestClient(app) as client:
            platform = PlatformClient(client, "source", value["token"])
            if value["mode"] == "export":
                ExportConnector(platform).import_ndjson(
                    Path(value["path"]), "crash", checkpoint=checkpoint
                )
            else:
                remote = httpx.Client(
                    base_url="https://fixture.invalid",
                    transport=httpx.MockTransport(
                        lambda _: httpx.Response(
                            200,
                            json={"records": [value["record"]], "next_cursor": None}
                            if value["mode"] == "rest"
                            else value["record"],
                        )
                    ),
                )
                connector = RestWebhookConnector(platform, remote, Path(value["path"]), b"k" * 32)
                if value["mode"] == "rest":
                    connector.import_page("crash", checkpoint=checkpoint)
                else:
                    connector.refresh_one(checkpoint=checkpoint)
    elif value["mode"] == "search_budget":
        from search_platform.search.admission import budget

        with budget(engine, claims):
            checkpoint("search_budget_committed")
    elif value["mode"] == "catalog":
        from search_platform.catalog.service import accept
        from search_platform.contracts.catalog import CatalogMutation

        accept(
            engine, claims, CatalogMutation.model_validate(value["mutation"]), checkpoint=checkpoint
        )
    elif value["mode"] == "snapshot":
        publish(engine, claims, "snapshot-1", checkpoint=checkpoint)
    elif value["mode"] == "bulk":
        work = bulk.claim(engine, claims)
        assert work is not None
        bulk.process(
            engine,
            claims,
            objects.ObjectStore(settings.object_storage_directory),
            work,
            checkpoint=checkpoint,
        )
    else:
        import os

        from sqlalchemy import create_engine

        worker = create_engine(os.environ["TEST_WORKER_URL"])
        work = claim(worker, claims.tenant_id)
        assert work is not None
        process(worker, work, checkpoint=checkpoint)


if __name__ == "__main__":
    main()
