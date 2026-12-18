"""Local-only Digikala preview for a disposable fixture and its V2 search service."""

import json
import os
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import OpaqueId
from search_platform.infrastructure.local_provision import issue_token

STATE = Path(os.environ["DEMO_STATE"])
SETTINGS = Settings()
API = os.environ["DEMO_API_URL"]
if httpx.URL(API).host not in {"127.0.0.1", "localhost"}:
    raise RuntimeError("The preview requires a loopback fixture API")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")
    q: str = Field(strict=True, min_length=1, max_length=256)
    category_choice: OpaqueId | None = None


@app.get("/")
def index() -> FileResponse:
    return FileResponse(Path(__file__).with_suffix(".html"), media_type="text/html")


@app.get("/demo/status")
def status() -> dict[str, Any]:
    status_data = json.loads((STATE / "status.json").read_bytes())
    return {
        k: status_data[k]
        for k in ("stage", "products", "categories", "category_prediction", "hybrid")
    }


@app.post("/demo/search")
async def search(body: Search, request: Request) -> dict[str, Any]:
    if request.headers.get("origin") not in (None, str(request.base_url).rstrip("/")):
        raise HTTPException(403, "Invalid origin")
    if status()["stage"] != "ready":
        raise HTTPException(503, "Catalog is still indexing")
    owner = json.loads((STATE / "owner.json").read_bytes())
    token = issue_token(
        SETTINGS,
        owner["tenant_id"],
        owner["source_id"],
        owner["principal"],
        owner["credential_version"],
    )
    headers = {"Authorization": "Bearer " + token, "Idempotency-Key": str(uuid4())}
    async with httpx.AsyncClient(base_url=API, timeout=15, trust_env=False) as client:
        start = perf_counter()
        reply = await client.post(
            "/v2/search",
            headers=headers,
            json={
                **body.model_dump(exclude_none=True),
                "size": 10,
                "facet_groups": [],
            },
        )
        ms = round((perf_counter() - start) * 1000)
        data = reply.json()
        if not reply.is_success:
            raise HTTPException(
                reply.status_code, data.get("error", {}).get("code", "Search failed")
            )
        if data.get("context"):
            freed = await client.post(
                "/v2/search/contexts/release",
                headers=headers,
                json={
                    "context": data["context"]["token"],
                },
            )
            if freed.status_code != 204:
                raise HTTPException(502, "Search context release failed")
    return {
        "items": data["items"],
        "item_total": data["item_total"],
        "ms": ms,
        "category_choice": data.get("category_choice"),
        "category_suggestions": data.get("category_suggestions", []),
    }
