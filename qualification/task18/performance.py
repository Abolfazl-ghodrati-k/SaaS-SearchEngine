"""Open-loop real API workload, semantic checks, and explicit local thresholds."""

import cProfile
import json
import logging
import os
import pstats
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from test_acceptance import body, setup
from test_bulk_object_import import prepare
from test_capability_parity import converge_item
from test_indexing import indexing
from test_projection import projection
from test_rich_catalog import drain_fanout, send
from test_rich_profile_search import rich

from search_platform.ingestion import bulk


def phase(client, token, name, query, rate=50, duration=30):
    samples = []
    errors = []
    start = time.perf_counter()

    def one():
        begin = time.perf_counter()
        try:
            response = client.post(
                "/v1/search", json=query, headers={"Authorization": "Bearer " + token}
            )
            if response.status_code != 200:
                errors.append(response.status_code)
            else:
                value = response.json()
                assert len({item["item_id"] for item in value["items"]}) == len(value["items"])
        except Exception as exc:
            errors.append(type(exc).__name__)
        samples.append((time.perf_counter() - begin) * 1000)

    with ThreadPoolExecutor(max_workers=128) as pool:
        for i in range(rate * duration):
            delay = start + i / rate - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            pool.submit(one)
    elapsed = time.perf_counter() - start
    ordered = sorted(samples)
    p95 = ordered[int(len(ordered) * 0.95) - 1]
    result = {
        "operation": name,
        "offered_qps": rate,
        "requests": len(samples),
        "errors": len(errors),
        "error_codes": sorted(set(map(str, errors))),
        "elapsed_seconds": elapsed,
        "achieved_qps": len(samples) / elapsed,
        "p50_ms": ordered[len(ordered) // 2],
        "p95_ms": p95,
        "p99_ms": ordered[int(len(ordered) * 0.99) - 1],
    }
    result["passed"] = (
        result["achieved_qps"] >= rate * 0.95
        and not errors
        and p95 <= 400
        and result["p99_ms"] <= 800
    )
    return result


def parallel_converge(f):
    from search_platform.indexing.store import claim as index_claim
    from search_platform.indexing.store import process as index_process
    from search_platform.indexing.visibility import (
        claim as visibility_claim,
    )
    from search_platform.indexing.visibility import (
        process as visibility_process,
    )
    from search_platform.projection.store import claim_work
    from search_platform.projection.worker import process_claim

    def drain(claim, process):
        with ThreadPoolExecutor(max_workers=4) as pool:
            while True:
                work = []
                for _ in range(8):
                    item = claim()
                    if item is None:
                        break
                    work.append(item)
                if not work:
                    return
                assert all(pool.map(process, work))

    tenant = f["tenants"][0]
    begin = time.perf_counter()
    drain(
        lambda: claim_work(f["worker"], tenant, "perf-project"),
        lambda w: process_claim(f["worker"], w, f["worker_settings"]),
    )
    projection_seconds = time.perf_counter() - begin
    begin = time.perf_counter()
    drain(
        lambda: index_claim(f["worker"], tenant, "perf-index"),
        lambda w: index_process(f["worker"], f["adapter"], w),
    )
    index_seconds = time.perf_counter() - begin
    begin = time.perf_counter()
    with f["admin"].connect() as c:
        from sqlalchemy import text

        names = (
            c.execute(
                text(
                    "SELECT physical_index FROM platform.search_generation WHERE tenant_id=:t AND state IN ('building','active')"
                ),
                {"t": tenant},
            )
            .scalars()
            .all()
        )
    for name in names:
        f["adapter"].refresh(name)
    drain(
        lambda: visibility_claim(f["worker"], tenant, "perf-visible"),
        lambda w: visibility_process(f["worker"], f["adapter"], w),
    )
    return {
        "projection_seconds": projection_seconds,
        "index_write_seconds": index_seconds,
        "visibility_seconds": time.perf_counter() - begin,
    }


def main():
    logging.getLogger().setLevel(logging.WARNING)
    with ExitStack() as resources:
        f = resources.enter_context(contextmanager(setup.__wrapped__)())
        f = resources.enter_context(contextmanager(projection.__wrapped__)(f))
        f = resources.enter_context(contextmanager(indexing.__wrapped__)(f))
        monkeypatch = pytest.MonkeyPatch()
        resources.callback(monkeypatch.undo)
        generation, brand = rich(f, monkeypatch)
        logging.getLogger("httpx").setLevel(logging.WARNING)
        if os.environ.get("PROFILE_ONLY"):
            profile = cProfile.Profile()
            profile.enable()
            for _ in range(30):
                response = f["client"].post(
                    "/v1/search",
                    json={"q": "shared", "size": 4},
                    headers={"Authorization": "Bearer " + f["tokens"][0]},
                )
                assert response.status_code == 200, response.text
            profile.disable()
            pstats.Stats(profile).sort_stats("cumtime").print_stats(45)
            return
        queries = {
            "lexical": {"q": "shared", "size": 4},
            "typed_filters": {
                "q": "shared",
                "size": 4,
                "filters": [{"field": "brand", "operator": "equals", "value": "brand"}],
            },
            "facets": {"q": "shared", "size": 4, "facets": ["brand", "group", "source"]},
            "same_offer_sort": {
                "q": "shared",
                "size": 4,
                "currency": "USD",
                "amount_scale": 2,
                "filters": [{"field": "stock", "operator": "equals", "value": "in_stock"}],
                "sort": {"field": "price", "direction": "asc"},
                "facets": ["seller", "price"],
            },
            "grouping": {
                "q": "shared",
                "size": 4,
                "grouping": "canonical_group",
                "facets": ["brand"],
            },
        }
        with httpx.Client(
            base_url="http://qualification-gateway:8018",
            timeout=10,
            trust_env=False,
            limits=httpx.Limits(max_connections=128, max_keepalive_connections=128),
        ) as client:
            results = [
                phase(client, f["tokens"][0], name, query) for name, query in queries.items()
            ]
        records = [
            body(
                event_id="perf-" + str(i),
                entity={"type": "item", "id": "perf-" + str(i)},
                payload={"title": "bulk throughput"},
            )
            for i in range(100)
        ]
        claims, store = prepare(f, records, id="performance")
        started = time.perf_counter()
        work = bulk.claim(f["runtime"], claims)
        assert bulk.process(f["runtime"], claims, store, work) == "completed"
        bulk_seconds = time.perf_counter() - started
        started = time.perf_counter()
        stages = parallel_converge(f)
        pipeline_seconds = time.perf_counter() - started
        index_seconds = stages["index_write_seconds"]
        started = time.perf_counter()
        changed = send(
            f,
            operation="replace",
            incarnation=brand["incarnation"],
            expected_head_revision=2,
            payload={"type": "brand", "name": "Performance"},
        )
        assert changed.status_code == 202
        drain_fanout(f, f["worker"])
        converge_item(f, UUID(generation["generation_id"]))
        fanout_seconds = time.perf_counter() - started
        result = {
            "scope": "local real API, four CPUs/1024MiB API container, four processes, diagnostic corpus; not regional production qualification",
            "thresholds": {
                "single_pod_per_operation_qps": 50,
                "generator_tolerance": 0.05,
                "p95_ms": 400,
                "p99_ms": 800,
                "error_rate": 0,
                "bulk_records_per_second": 10,
                "index_documents_per_second": 10,
                "fanout_seconds": 10,
                "end_to_end_documents_per_second": 5,
            },
            "search": results,
            "bulk": {
                "records": 100,
                "seconds": bulk_seconds,
                "records_per_second": 100 / bulk_seconds,
            },
            "indexing": {
                "documents": 100,
                "seconds": index_seconds,
                "documents_per_second": 100 / index_seconds,
                "pipeline_seconds": pipeline_seconds,
                "end_to_end_documents_per_second": 100 / pipeline_seconds,
                "stages": stages,
            },
            "fanout": {"dependent_items": 2, "seconds": fanout_seconds},
        }
        Path("/evidence/finish-performance-local.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
