"""Bounded local rich ingestion/fan-out and maximum admitted snapshot measurements."""

import json
import logging
import os
import time
from contextlib import ExitStack
from pathlib import Path

import pytest
from fixture_resources import fixture_resource
from performance import parallel_converge
from sqlalchemy import text
from test_acceptance import body, setup
from test_bulk_object_import import prepare, status
from test_indexing import indexing
from test_projection import projection
from test_publication import publication, publication_body
from test_rich_catalog import drain_fanout, ref, send
from test_rich_profile_search import rich
from test_snapshot import auth, checkpoint, complete, create, expected, item, put, snapshot_setup

from search_platform.ingestion import bulk

THRESHOLDS = {
    "bulk_records_per_second": 10,
    "engine_index_documents_per_second": 10,
    "pipeline_documents_per_second": 5,
    "rich_fanout_102_dependents_seconds": 60,
    "atomic_snapshot_1000_items_seconds": 100,
    "errors": 0,
}


def measure_rich(converge=parallel_converge, *, worker_context=None):
    with ExitStack() as resources:
        f = resources.enter_context(fixture_resource(setup))
        f = resources.enter_context(fixture_resource(projection, f))
        f = resources.enter_context(fixture_resource(indexing, f))
        monkeypatch = pytest.MonkeyPatch()
        resources.callback(monkeypatch.undo)
        generation, brand = rich(f, monkeypatch)
        if worker_context is not None:
            consumers = resources.enter_context(worker_context(f))
            converge = consumers.converge
        records = [
            body(
                event_id="rich-perf-" + str(i),
                entity={"type": "item", "id": "rich-perf-" + str(i)},
                payload={"title": "rich bulk throughput", "catalog": {"brand": ref(brand)}},
            )
            for i in range(100)
        ]
        start = time.perf_counter()
        claims, store = prepare(f, records, id="rich-performance")
        staging_seconds = time.perf_counter() - start
        start = time.perf_counter()
        work = bulk.claim(f["runtime"], claims)
        assert bulk.process(f["runtime"], claims, store, work) == "completed"
        bulk_seconds = time.perf_counter() - start
        outcome = status(f, id="rich-performance").json()
        assert outcome["accepted"] == 100 and outcome["rejected"] == 0
        result = publication(
            f,
            0,
            ["rich-perf-" + str(i) for i in range(100)],
            publication_body(
                ["rich-perf-" + str(i) for i in range(100)], publication_id="rich-performance"
            ),
        )
        assert result.status_code == 202, result.text
        drain_fanout(f, f["worker"])
        start = time.perf_counter()
        stages = converge(f)
        pipeline_seconds = time.perf_counter() - start
        start = time.perf_counter()
        changed = send(
            f,
            operation="replace",
            incarnation=brand["incarnation"],
            expected_head_revision=2,
            payload={"type": "brand", "name": "Rich fanout performance"},
        )
        assert changed.status_code == 202, changed.text
        drain_fanout(f, f["worker"])
        fanout_stages = converge(f)
        fanout_seconds = time.perf_counter() - start
        with f["admin"].connect() as connection:
            converged = connection.execute(
                text("""SELECT count(*) FROM platform.item_materialization m
                JOIN platform.canonical_item c USING(placement_bucket,tenant_id,item_id)
                WHERE m.tenant_id=:t AND m.source_head_revision=c.head_revision
                AND m.document->'catalog'->>'brand_name'='Rich fanout performance'"""),
                {"t": f["tenants"][0]},
            ).scalar_one()
            outstanding_fanout = connection.execute(
                text(
                    "SELECT count(*) FROM platform.catalog_fanout WHERE tenant_id=:t AND state!='completed'"
                ),
                {"t": f["tenants"][0]},
            ).scalar_one()
        assert converged == 102 and outstanding_fanout == 0, (converged, outstanding_fanout)
        query = f["client"].post(
            "/v1/search", json={"q": "rich bulk", "size": 4, "facets": ["brand"]}, headers=auth(f)
        )
        assert query.status_code == 200 and query.json()["item_total"] == 100, query.text
        assert query.json()["facets"]["brand"] == [{"value": "brand", "count": 100}]
        return {
            "records": 100,
            "staging_seconds": staging_seconds,
            "bulk_seconds": bulk_seconds,
            "bulk_records_per_second": 100 / bulk_seconds,
            "pipeline_seconds": pipeline_seconds,
            "pipeline_documents_per_second": 100 / pipeline_seconds,
            "engine_index_documents_per_second": 100 / stages["index_write_seconds"],
            "stages": stages,
            "fanout": {
                "dependents": converged,
                "seconds": fanout_seconds,
                "stages": fanout_stages,
                "outstanding": outstanding_fanout,
            },
            "published_search_and_facet_parity": True,
        }


def stage_snapshot(f, number):
    boundary = checkpoint(f).json()
    identifier = "max-snapshot-" + str(number)
    values = [
        item("snapshot-load-" + str(i), "snapshot iteration " + str(number)) for i in range(1000)
    ]
    result = create(
        f,
        {
            "schema_version": "1.0",
            "snapshot_id": identifier,
            "scope_id": "items",
            **{k: boundary[k] for k in ("authority_generation", "scope_epoch")},
            "expected_mutation_revision": boundary["mutation_revision"],
        },
    )
    assert result.status_code == 202, result.text
    for chunk in range(10):
        result = put(f, chunk, values[chunk * 100 : (chunk + 1) * 100], snapshot=identifier)
        assert result.status_code == 202, result.text
    result = complete(f, 10, 1000, expected(values), snapshot=identifier)
    assert result.status_code == 202, result.text
    return identifier


def measure_snapshots():
    with ExitStack() as resources:
        f = resources.enter_context(fixture_resource(setup))
        f = resources.enter_context(fixture_resource(snapshot_setup, f))
        results = []
        for number in range(2):
            start = time.perf_counter()
            identifier = stage_snapshot(f, number)
            staging_seconds = time.perf_counter() - start
            start = time.perf_counter()
            response = f["client"].post(f"/v1/snapshots/{identifier}/publication", headers=auth(f))
            seconds = time.perf_counter() - start
            assert response.status_code == 200, response.text
            assert response.json()["published_count"] == 1000
            with f["admin"].connect() as connection:
                counts = connection.execute(
                    text("""SELECT count(*),count(DISTINCT scope_epoch),min(head_revision),max(head_revision),min(domain_revision),max(domain_revision),min(scope_epoch),max(scope_epoch)
                FROM platform.canonical_item WHERE tenant_id=:t AND lifecycle='active' AND metadata->>'title'=:title"""),
                    {"t": f["tenants"][0], "title": "snapshot iteration " + str(number)},
                ).one()
            assert tuple(counts) == (
                1000,
                1,
                number + 2,
                number + 2,
                number + 1,
                number + 1,
                number + 2,
                number + 2,
            ), counts
            repeated = f["client"].post(f"/v1/snapshots/{identifier}/publication", headers=auth(f))
            assert repeated.status_code == 200 and repeated.json()["duplicate"]
            results.append(
                {
                    "operation": "initial" if number == 0 else "whole_scope_replace",
                    "items": 1000,
                    "chunks": 10,
                    "staging_seconds": staging_seconds,
                    "authority_commit_seconds": seconds,
                    "items_per_second": 1000 / seconds,
                    "exact_boundary_and_retry": True,
                }
            )
        return results


def main():
    logging.getLogger().setLevel(logging.WARNING)
    Path("/evidence/finish-ingestion-performance-thresholds.json").write_text(
        json.dumps(THRESHOLDS, indent=2)
    )
    consumers = int(os.environ.get("TASK18_PERSISTENT_CONSUMERS", "0"))
    if consumers:
        from persistent_workers import Workers

        rich_result = measure_rich(worker_context=lambda fixture: Workers(fixture, consumers))
    else:
        rich_result = measure_rich()
    snapshot_results = measure_snapshots()
    passed = (
        rich_result["bulk_records_per_second"] >= THRESHOLDS["bulk_records_per_second"]
        and rich_result["engine_index_documents_per_second"]
        >= THRESHOLDS["engine_index_documents_per_second"]
        and rich_result["pipeline_documents_per_second"]
        >= THRESHOLDS["pipeline_documents_per_second"]
        and rich_result["fanout"]["seconds"] <= THRESHOLDS["rich_fanout_102_dependents_seconds"]
        and rich_result["stages"].get("failed_attempts", 0) == 0
        and rich_result["fanout"]["stages"].get("failed_attempts", 0) == 0
        and all(
            r["authority_commit_seconds"] <= THRESHOLDS["atomic_snapshot_1000_items_seconds"]
            for r in snapshot_results
        )
    )
    result = {
        "scope": "local synthetic real canonical workflow; separate from administrative corpus seeding",
        "persistent_consumer_processes": consumers,
        "thresholds": THRESHOLDS,
        "rich": rich_result,
        "snapshots": snapshot_results,
        "passed": passed,
    }
    Path("/evidence/finish-ingestion-performance.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
