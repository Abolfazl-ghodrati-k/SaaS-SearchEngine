"""Runnable fixed-source full catalog export, REST refresh and webhook adapter."""

import argparse
import hashlib
import json
import os
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request

from search_platform.connectors.catalog_connectors import (
    ConnectorFailure,
    ExportConnector,
    PlatformClient,
    RestWebhookConnector,
)


def clients(config: dict[str, Any]) -> tuple[httpx.Client, PlatformClient, httpx.Client]:
    client = httpx.Client(base_url=config["platform_url"], timeout=10, trust_env=False)
    platform = PlatformClient(client, config["source_id"], os.environ[config["platform_token_env"]])
    remote = httpx.Client(
        base_url=config.get("remote_url", "http://localhost"),
        headers={"Authorization": "Bearer " + os.environ[config["remote_token_env"]]}
        if config.get("remote_token_env")
        else {},
        timeout=10,
        trust_env=False,
    )
    return client, platform, remote


def transport(
    config: dict[str, Any], platform: PlatformClient, remote: httpx.Client
) -> RestWebhookConnector:
    # REST-only adapters still use a distinct random local key; it is never exposed.
    key = (
        os.environ[config["webhook_key_env"]].encode()
        if config.get("webhook_key_env")
        else hashlib.sha256(os.urandom(32)).digest()
    )
    return RestWebhookConnector(platform, remote, Path(config["state_path"]), key)


def webhook_app(config: dict[str, Any]) -> FastAPI:
    from contextlib import asynccontextmanager

    stop = threading.Event()
    heartbeat = [0.0]

    def refresh() -> None:
        client, platform, remote = clients(config)
        connector = transport(config, platform, remote)
        try:
            while not stop.is_set():
                try:
                    worked = connector.refresh_one()
                    heartbeat[0] = time.monotonic()
                    if worked:
                        continue
                except (ConnectorFailure, httpx.HTTPError):
                    pass  # Durable pending work survives; retry after bounded delay.
                stop.wait(1)
        finally:
            connector.close()
            remote.close()
            client.close()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        thread = threading.Thread(target=refresh, daemon=True)
        thread.start()
        yield
        stop.set()
        thread.join(timeout=12)

    application = FastAPI(lifespan=lifespan)

    @application.post("/webhooks/catalog")
    async def receive(request: Request) -> dict[str, bool]:
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 1048576:
                raise HTTPException(413, "WEBHOOK_BODY_LIMIT")
            data.extend(chunk)
        client, platform, remote = clients(config)
        connector = transport(config, platform, remote)
        try:
            duplicate = connector.webhook(
                request.headers.get("X-Delivery-ID", ""),
                bytes(data),
                request.headers.get("X-Signature-SHA256", ""),
            )
            return {"queued": True, "duplicate": duplicate}
        except ConnectorFailure as exc:
            raise HTTPException(400, str(exc)) from exc
        finally:
            connector.close()
            remote.close()
            client.close()

    @application.get("/health/ready")
    def ready() -> dict[str, bool]:
        if stop.is_set() or time.monotonic() - heartbeat[0] > 15:
            raise HTTPException(503, "CONNECTOR_WORKER_UNAVAILABLE")
        return {"ready": True}

    return application


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("export", "rest", "webhook"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--run-id")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8098)
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    if args.mode == "webhook":
        if not config.get("webhook_key_env"):
            parser.error("webhook requires webhook_key_env")
        import uvicorn

        uvicorn.run(webhook_app(config), host=args.host, port=args.port)
        return
    if not args.run_id or args.mode == "export" and args.file is None:
        parser.error("imports require run-id and export requires file")
    client, platform, remote = clients(config)
    try:
        if args.mode == "export":
            assert args.file is not None
            print(
                json.dumps(
                    {"records": ExportConnector(platform).import_ndjson(args.file, args.run_id)}
                )
            )
        else:
            connector = transport(config, platform, remote)
            try:
                while connector.import_page(args.run_id):
                    pass
                print(json.dumps({"completed": True, "run_id": args.run_id}))
            finally:
                connector.close()
    finally:
        remote.close()
        client.close()


if __name__ == "__main__":
    main()
