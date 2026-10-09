"""Local read-only load generator gateway; not a production ingress."""

import asyncio
import cProfile
import io
import itertools
import json
import os
import pstats
import resource
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token


@asynccontextmanager
async def lifespan(app):
    app.state.executor = ThreadPoolExecutor(max_workers=128, thread_name_prefix="task18-load-http")
    app.state.client = httpx.Client(
        timeout=5,
        trust_env=False,
        limits=httpx.Limits(max_connections=256, max_keepalive_connections=100, keepalive_expiry=2),
    )
    app.state.settings = Settings()
    app.state.engine = httpx.Client(
        base_url=app.state.settings.opensearch_url,
        auth=(
            app.state.settings.opensearch_username,
            app.state.settings.opensearch_password.get_secret_value(),
        ),
        verify=app.state.settings.opensearch_verify_certs,
        timeout=10,
        trust_env=False,
    )
    app.state.manifest = (
        json.loads(Path("/evidence/finish-scale-manifest.json").read_text())
        if Path("/evidence/finish-scale-manifest.json").exists()
        else None
    )
    app.state.profiler = (
        cProfile.Profile() if os.environ.get("QUALIFICATION_PROFILE") == "1" else None
    )
    if app.state.profiler is not None:
        app.state.profiler.enable()
    app.state.upstream_slots = asyncio.Semaphore(128)
    app.state.upstream_reserved = 0
    app.state.transport_errors = {}
    app.state.credentials = {}
    app.state.pages = {}
    app.state.page_locks = {}
    app.state.metrics = {
        "requests": 0,
        "errors": 0,
        "inflight": 0,
        "max_inflight": 0,
        "pagination_pages": 0,
        "complete_traversals": 0,
        "expired_traversals": 0,
    }
    yield
    if app.state.profiler is not None:
        app.state.profiler.disable()
    app.state.executor.shutdown(wait=True, cancel_futures=True)
    app.state.client.close()
    app.state.engine.close()


app = FastAPI(lifespan=lifespan)
replicas = int(os.environ.get("QUALIFICATION_REPLICAS", "1"))
counter = itertools.count()


async def upstream(method, content, authorization, params=None):
    if app.state.upstream_reserved >= 256:
        return httpx.Response(503, json={"error": "LOCAL_LOAD_GATEWAY_CAPACITY_EXCEEDED"})
    app.state.upstream_reserved += 1
    try:
        async with app.state.upstream_slots:
            first = next(counter) % replicas
            for offset in range(min(2, replicas)):
                replica = (first + offset) % replicas + 1
                url = f"http://search-platform-qualification-api-{replica}:8000/v1/search"
                try:
                    return await asyncio.get_running_loop().run_in_executor(
                        app.state.executor,
                        lambda: app.state.client.request(
                            method,
                            url,
                            params=params,
                            content=content,
                            headers={
                                "authorization": authorization,
                                "content-type": "application/json",
                            },
                        ),
                    )
                except httpx.TransportError as exc:
                    kind = type(exc).__name__
                    if kind not in (
                        "ConnectError",
                        "ConnectTimeout",
                        "ReadTimeout",
                        "WriteError",
                        "WriteTimeout",
                        "ReadError",
                        "RemoteProtocolError",
                        "PoolTimeout",
                    ):
                        kind = "OTHER"
                    errors = app.state.transport_errors
                    errors[kind] = errors.get(kind, 0) + 1
                    continue
            return httpx.Response(503, json={"error": "LOCAL_QUALIFICATION_UPSTREAM_UNAVAILABLE"})
    finally:
        app.state.upstream_reserved -= 1


@app.api_route("/v1/search", methods=["GET", "POST"])
async def forward(request: Request):
    response = await upstream(
        request.method,
        await request.body(),
        request.headers.get("authorization", ""),
        request.query_params,
    )
    return Response(
        response.content, status_code=response.status_code, media_type="application/json"
    )


@app.get("/search")
async def benchmark(operation: str = "lexical", i: int = 0):
    manifest = app.state.manifest
    if manifest is None or len(manifest["tenants"]) != 100 or manifest["root_count"] != 2000000:
        return Response(
            '{"error":"COMPLETE_SCALE_FIXTURE_REQUIRED"}',
            status_code=503,
            media_type="application/json",
        )
    tenants = manifest["tenants"]
    if os.environ.get("TASK18_SKEW") == "dominant":
        index = 0 if i % 10 < 8 else 1 + (i // 10 * 2 + i % 10 - 8) % 99
    else:
        index = i % len(tenants)
    tenant = tenants[index]
    entry = app.state.credentials.get(tenant["tenant"])
    if entry is None or entry[0] < time.time():
        entry = (
            time.time() + 600,
            issue_token(
                app.state.settings,
                tenant["tenant"],
                tenant["source"],
                tenant["principal"],
                tenant["credential_version"],
            ),
        )
        app.state.credentials[tenant["tenant"]] = entry
    queries = {
        "lexical": {"q": f"load-{i % 19997:05d}", "size": 4},
        "filtered": {
            "q": "shared",
            "size": 4,
            "filters": [{"field": "brand", "operator": "equals", "value": "brand"}],
        },
        "price_sort": {
            "q": "shared",
            "size": 4,
            "currency": "USD",
            "amount_scale": 2,
            "filters": [{"field": "stock", "operator": "equals", "value": "in_stock"}],
            "sort": {"field": "price", "direction": "asc"},
            "facets": ["seller", "price"],
        },
        "faceted": {"q": "shared", "size": 4, "facets": ["brand", "group", "source"]},
        "grouped": {"q": "shared", "size": 4, "grouping": "canonical_group", "facets": ["brand"]},
        "pagination": {
            "q": "shared",
            "size": 1,
            "sort": {"field": "identifier", "direction": "asc"},
        },
    }
    if operation not in queries:
        return Response(status_code=400)
    metrics = app.state.metrics
    metrics["requests"] += 1
    # Include serialized cursor waiters in the local ingress bound. Upstream
    # slots alone do not bound requests waiting for their source's page lock.
    if metrics["inflight"] >= 256:
        metrics["errors"] += 1
        return Response(
            '{"error":"LOCAL_LOAD_GATEWAY_CAPACITY_EXCEEDED"}',
            status_code=503,
            media_type="application/json",
        )
    metrics["inflight"] += 1
    metrics["max_inflight"] = max(metrics["max_inflight"], metrics["inflight"])
    page_lock = None
    page_lock_owned = False
    try:
        query = queries[operation]
        if operation == "pagination":
            page_lock = app.state.page_locks.setdefault(tenant["tenant"], asyncio.Lock())
            await page_lock.acquire()
            page_lock_owned = True
            page = app.state.pages.get(tenant["tenant"])
            if page is not None and time.monotonic() - page["began"] > 110:
                metrics["expired_traversals"] += 1
                app.state.pages.pop(tenant["tenant"])
                page = None
            if page is not None:
                query = {**query, "cursor": page["cursor"]}
        response = await upstream("POST", json.dumps(query).encode(), "Bearer " + entry[1])
        if response.status_code == 200:
            value = response.json()
            expected = (
                1 if operation in ("lexical", "price_sort") else 2 if operation == "filtered" else 3
            )
            assert value["item_total"] == expected
            assert len({item["item_id"] for item in value["items"]}) == len(value["items"])
            if operation == "price_sort":
                assert value["selected_offers"] == {"a": "blue"} and value["facets"]["price"] == [
                    {"value": "1200", "count": 1}
                ]
            if operation == "grouped":
                assert value["group_total"] == 2
            if operation == "pagination":
                page = app.state.pages.get(
                    tenant["tenant"], {"seen": [], "began": time.monotonic()}
                )
                seen = page["seen"] + [item["item_id"] for item in value["items"]]
                assert seen == ["a", "b", "shared"][: len(seen)]
                metrics["pagination_pages"] += 1
                if value["next_cursor"]:
                    assert len(seen) < 3
                    app.state.pages[tenant["tenant"]] = {
                        **page,
                        "seen": seen,
                        "cursor": value["next_cursor"],
                    }
                else:
                    assert seen == ["a", "b", "shared"]
                    metrics["complete_traversals"] += 1
                    app.state.pages.pop(tenant["tenant"], None)
        if response.status_code != 200:
            metrics["errors"] += 1
            if operation == "pagination" and response.status_code in (409, 410):
                code = response.json().get("error", {}).get("code")
                if code in ("SEARCH_CURSOR_STALE", "SEARCH_CURSOR_EXPIRED"):
                    # Expose the typed fault, then recover on the next arrival
                    # with a new traversal. Never hide or retry its response.
                    app.state.pages.pop(tenant["tenant"], None)
        return Response(
            response.content, status_code=response.status_code, media_type="application/json"
        )
    except (AssertionError, ValueError, KeyError):
        metrics["errors"] += 1
        return Response(
            '{"error":"BENCHMARK_SEMANTIC_MISMATCH"}',
            status_code=502,
            media_type="application/json",
        )
    finally:
        if page_lock is not None and page_lock_owned:
            page_lock.release()
        metrics["inflight"] -= 1


@app.get("/metrics")
def metrics():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return {
        **app.state.metrics,
        "transport_errors": dict(app.state.transport_errors),
        "process": {
            "scope": "local gateway; API container stats captured separately",
            "cpu_user_seconds": usage.ru_utime,
            "cpu_system_seconds": usage.ru_stime,
            "rss_kib": usage.ru_maxrss,
        },
    }


@app.api_route("/engine/{route:path}", methods=["GET", "POST"])
async def engine_metrics(route: str, request: Request):
    allowed = {
        "_nodes/stats/os,process,jvm,thread_pool,transport,http,fs",
        "_stats/search,segments,store,docs",
        "_cluster/health",
        "_cache/clear",
    }
    if route not in allowed or (request.method == "POST") != (route == "_cache/clear"):
        return Response(status_code=404)
    response = await asyncio.get_running_loop().run_in_executor(
        app.state.executor,
        lambda: app.state.engine.request(request.method, "/" + route, params=request.query_params),
    )
    return Response(
        response.content, status_code=response.status_code, media_type="application/json"
    )


@app.get("/profile")
def profile():
    if app.state.profiler is None:
        return Response(status_code=404)
    output = io.StringIO()
    pstats.Stats(app.state.profiler, stream=output).sort_stats("cumtime").print_stats(35)
    return Response(output.getvalue(), media_type="text/plain")
