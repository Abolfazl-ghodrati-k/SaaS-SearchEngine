"""Bounded, serial disposable engine parity and actual request-driver evidence.

The full-source comparator is the current revision with only source includes
replaced. It is never a production fallback. No payloads/PITs are saved.
"""

import json
import os
import platform
import statistics
import time
import tracemalloc
from copy import deepcopy
from uuid import uuid4

import pytest
from pydantic_core import from_json
from sqlalchemy import event
from test_acceptance import setup as setup
from test_extended_rich_profile import extended
from test_indexed_compact_hits import (
    BASE,
    NOW,
    artifact,
    document,
    full_fields,
    winner,
)
from test_indexing import create_fixture_index, delete_fixture_indexes
from test_indexing import indexing as indexing
from test_profile_search import search
from test_projection import projection as projection
from test_rich_profile_search import rich

from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest, ProfileSearchResponse
from search_platform.contracts.search import SearchItem
from search_platform.indexing.compiled_index import construction_body
from search_platform.indexing.document import identity, index_name
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search import indexed
from search_platform.search.api import router
from search_platform.search.candidates import freeze_time
from search_platform.search.indexed_fields import hit_fields
from search_platform.search.profile import _parse_page, compile_query
from search_platform.tenancy.authentication import verify_bearer

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def partition(payload):
    hits = payload.get("hits", {})
    aggs = payload.get("aggregations", {})
    envelope = {k: v for k, v in payload.items() if k not in ("hits", "aggregations")}
    # Top-level member contributions include key, colon, and their comma. The
    # envelope owns outer braces; this sums exactly to the single serializer.
    hit_bytes = len(encode({"hits": hits})) - 1 if "hits" in payload else 0
    agg_bytes = len(encode({"aggregations": aggs})) - 1 if "aggregations" in payload else 0
    total = len(encode(payload))
    source_bytes = sum(len(encode(h["_source"])) for h in hits.get("hits", []))
    return {
        "reserialized_total": total,
        "hits": hit_bytes,
        "aggregations": agg_bytes,
        "remaining_envelope": total - hit_bytes - agg_bytes,
        "source_within_hits": source_bytes,
        "other_envelope_check": len(encode(envelope)),
    }


def public_model(hits, compiled, request, total):
    return ProfileSearchResponse(
        items=[SearchItem(item_id=h["item_id"], title=h["title"]) for h in hits[: request.size]],
        selected_offers={
            h["item_id"]: value
            for h in hits[: request.size]
            if (value := winner(h, compiled, request)) is not None
        },
        item_total=total,
        facets={},
        facet_metadata={},
        next_cursor=None,
        total_scope="indexed_pit_matches",
        compiled_semantic_digest="sha256:" + "0" * 64,
        generation_id="00000000-0000-0000-0000-000000000001",
    )


def serialize_public(model):
    field = next(
        r.response_field
        for r in router.routes
        if getattr(r, "path", None) == "/v1/search" and "POST" in getattr(r, "methods", set())
    )
    return field.serialize_json(model)


def offline(raw, compiled, request, body):
    def decode():
        return from_json(raw, allow_inf_nan=False)

    decoded = decode()

    def validate():
        # Title parsing attaches raw order to its identity dict. Reset only
        # this transient parser annotation when reusing the decoded fixture.
        for raw_hit in decoded["hits"]["hits"]:
            raw_hit["_source"].pop("order", None)
        hits = _parse_page(
            OpenSearch,
            decoded,
            body,
            "tenant",
            request.size + 1,
            rich=compiled.index_contract.schema_version != "title-index-v1",
        )
        selected = {
            h["item_id"]: value
            for h in hits[: request.size]
            if (value := winner(h, compiled, request)) is not None
        }
        return hits, selected

    hits, selected = validate()
    kwargs = dict(
        items=[{"item_id": h["item_id"], "title": h["title"]} for h in hits[: request.size]],
        selected_offers=selected,
        item_total=decoded["hits"]["total"]["value"],
        facets={},
        facet_metadata={},
        next_cursor=None,
        total_scope="indexed_pit_matches",
        compiled_semantic_digest="sha256:" + "0" * 64,
        generation_id="00000000-0000-0000-0000-000000000001",
    )
    model = ProfileSearchResponse(**kwargs)
    stages = {
        "json_decode": decode,
        "validation_and_selection": validate,
        "model_construction": lambda: ProfileSearchResponse(**kwargs),
        "public_serialization": lambda: serialize_public(model),
    }
    result = {}
    for name, callback in stages.items():
        for _ in range(3):
            callback()
        samples = []
        for _ in range(20):
            start = time.perf_counter_ns()
            callback()
            samples.append(time.perf_counter_ns() - start)
        tracemalloc.start()
        callback()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        result[name] = {
            "median_ns": statistics.median(samples),
            "min_ns": min(samples),
            "max_ns": max(samples),
            "tracemalloc_peak_bytes_one_extra_call": peak,
        }
    return result


def test_live_same_pit_shapes_and_bounded_measurements():
    settings = Settings()
    adapter = OpenSearch(settings)
    observations = []
    timings = []
    # Twelve deterministic serial shapes; one old/new search per shape. Facets
    # and group enumeration are separately compared at the same PIT/frozen time.
    cases = [
        ("title-small", "title-index-v1", 3, 0, {}),
        ("rich-v1", "catalog-index-v1", 3, 2, {}),
        (
            "attribute-root",
            "catalog-index-v2",
            3,
            2,
            {
                "filters": [
                    {"field": "color", "operator": "equals", "value": "red"},
                    {"field": "brand", "operator": "equals", "value": "brand"},
                ],
                "sort": {"field": "views", "direction": "desc"},
                "facets": ["color", "brand"],
            },
        ),
        (
            "same-offer",
            "catalog-index-v2",
            3,
            2,
            {
                "currency": "USD",
                "amount_scale": 2,
                "filters": [
                    {"field": "price_amount", "operator": "range", "value": {"lte": 100}},
                    {"field": "stock_state", "operator": "equals", "value": "in_stock"},
                ],
                "sort": {"field": "price_amount", "direction": "asc"},
                "facets": ["seller_id"],
            },
        ),
        (
            "arrays-asc",
            "catalog-index-v2",
            3,
            64,
            {"sort": {"field": "service_area_ids", "direction": "asc"}},
        ),
        (
            "arrays-desc",
            "catalog-index-v2",
            3,
            64,
            {"sort": {"field": "service_area_ids", "direction": "desc"}},
        ),
        (
            "all-missing",
            "catalog-index-v2",
            3,
            64,
            {"sort": {"field": "delivery_minutes", "direction": "desc"}},
        ),
        (
            "grouped",
            "catalog-index-v2",
            3,
            64,
            {"grouping": "canonical_group", "facets": ["brand"]},
        ),
        ("max-page-offers", "catalog-index-v2", 101, 64, {"size": 100}),
        (
            "oversized-arrays",
            "catalog-index-v2",
            101,
            64,
            {"size": 100, "sort": {"field": "service_area_ids", "direction": "asc"}},
        ),
        (
            "attribute-sort",
            "catalog-index-v2",
            3,
            2,
            {"sort": {"field": "color", "direction": "desc"}, "facets": ["color"]},
        ),
        ("empty", "catalog-index-v2", 0, 0, {}),
    ]
    requested_cases = os.environ.get("IMPL02A_CASES")
    if requested_cases:
        cases = [case for case in cases if case[0] in requested_cases.split(",")]
    try:
        for label, schema, count, offers, options in cases:
            compiled = artifact(schema)
            request = ProfileSearchRequest(
                q="shared", size=20, **{k: v for k, v in options.items() if k != "size"}
            )
            if "size" in options:
                request.size = options["size"]
            body, _, _ = compile_query(compiled, request, "tenant")
            body = freeze_time(body, NOW.isoformat())
            generation = uuid4()
            name = index_name(generation)
            pit = None
            try:
                create_fixture_index(adapter, name, construction_body(compiled, {}))
                documents = [document(f"item-{i:03}", schema, offers) for i in range(count)]
                # A foreign tenant is indexed in the same physical generation;
                # query isolation and strict parser checks both remain active.
                foreign = document("foreign", schema, 2)
                foreign["tenant_id"] = "foreign-tenant"
                documents.append(foreign)
                lines = []
                for source in documents:
                    if schema.startswith("catalog-index-"):
                        source.update(lifecycle="active", searchable=True)
                        source["group_key"] = (
                            "group-" + str(int(source["item_id"][-3:]) % 2)
                            if source["item_id"] != "foreign"
                            else "foreign"
                        )
                        if schema.endswith("v2"):
                            source["views"] = 10
                        if label == "oversized-arrays":
                            for offer in source["offers"]:
                                offer["service_area_ids"] = [
                                    f"area-{n:02}-" + "x" * 120 for n in range(32)
                                ]
                        if label == "same-offer":
                            source["offers"][0]["price_amount"] = 101
                            source["offers"][1]["stock_state"] = "out_of_stock"
                    else:
                        source.update(lifecycle="active", searchable=True)
                    lines.extend(
                        [
                            encode(
                                {
                                    "index": {
                                        "_index": name,
                                        "_id": identity(source["tenant_id"], source["item_id"]),
                                    }
                                }
                            ),
                            encode(source),
                        ]
                    )
                response = adapter.request(
                    "POST",
                    "/_bulk",
                    content=b"\n".join(lines) + b"\n",
                    headers={"Content-Type": "application/x-ndjson"},
                    params={"refresh": "true"},
                )
                assert response.status_code == 200 and not response.json()["errors"]
                response = adapter.request(
                    "POST", f"/{name}/_search/point_in_time", params={"keep_alive": "120s"}
                )
                assert response.status_code == 200
                pit = response.json()["pit_id"]
                observed = {
                    "label": label,
                    "schema": schema,
                    "items": count,
                    "offers_per_item": offers,
                    "cap": min(settings.search_batch_bytes, settings.search_memory_bytes // 64),
                    "postgres_statements": 0,
                    "postgres_transactions": 0,
                }
                results = {}
                for mode, fields in (
                    ("full", full_fields(compiled, request)),
                    ("compact", hit_fields(compiled, request)),
                ):
                    query = {
                        **body,
                        "pit": {"id": pit},
                        "size": request.size + 1,
                        "track_total_hits": True,
                        "_source": fields,
                    }
                    entry = {"fields": fields, "engine_attempts": 1}
                    try:
                        response = adapter.request(
                            "POST",
                            "/_search",
                            json=query,
                            params={"allow_partial_search_results": "false"},
                            max_response_bytes=observed["cap"],
                        )
                        assert response.status_code == 200, response.text[:100]
                        raw = response.content
                        data = from_json(raw, allow_inf_nan=False)
                        hits = _parse_page(
                            adapter,
                            deepcopy(data),
                            body,
                            "tenant",
                            request.size + 1,
                            rich=schema != "title-index-v1",
                        )
                        model = public_model(
                            hits, compiled, request, data["hits"]["total"]["value"]
                        )
                        entry.update(
                            raw_decoded_bytes=len(raw),
                            partition=partition(data),
                            public_bytes=len(serialize_public(model)),
                            status="ok",
                        )
                        results[mode] = (hits, model)
                        if os.environ.get("IMPL02A_OFFLINE") == "1" and label in (
                            "title-small",
                            "attribute-root",
                            "arrays-asc",
                        ):
                            timings.append(
                                {
                                    "label": label,
                                    "mode": mode,
                                    "stages": offline(raw, compiled, request, body),
                                }
                            )
                    except EngineFailure as failure:
                        assert failure.code == "ENGINE_RESPONSE_BYTE_LIMIT"
                        entry.update(status="failure", error=failure.code)
                    observed[mode] = entry
                if len(results) == 2:
                    old, new = results["full"], results["compact"]
                    assert old[1] == new[1]
                    assert [[h[k] for k in BASE + ["order"]] for h in old[0]] == [
                        [h[k] for k in BASE + ["order"]] for h in new[0]
                    ]
                    if offers and label != "same-offer":
                        assert set(new[1].selected_offers.values()) == {"offer-001"}
                    observed["parity"] = True
                    if label == "same-offer":
                        assert new[1].item_total == 0
                if label == "max-page-offers":
                    assert observed["compact"]["status"] == "ok"
                if label == "oversized-arrays":
                    assert observed["compact"]["error"] == "ENGINE_RESPONSE_BYTE_LIMIT"
                if request.facets:
                    a = indexed._facets(
                        adapter, settings, compiled, request, body, pit, NOW.isoformat()
                    )
                    b = indexed._facets(
                        adapter, settings, compiled, request, body, pit, NOW.isoformat()
                    )
                    assert a == b
                    observed["facet_parity"] = True
                if request.grouping == "canonical_group":
                    assert indexed._group_totals(adapter, settings, body, pit) == (3, 2)
                    reps = []
                    for fields in (full_fields(compiled, request), hit_fields(compiled, request)):
                        query = {**body, "pit": {"id": pit}, "_source": fields}
                        reps.append(
                            indexed._group_page(
                                adapter, settings, query, body, "tenant", 20, None, []
                            )
                        )
                    assert [
                        (h["item_id"], h["group_key"], h["order"], winner(h, compiled, request))
                        for h in reps[0]
                    ] == [
                        (h["item_id"], h["group_key"], h["order"], winner(h, compiled, request))
                        for h in reps[1]
                    ]
                    observed["group_parity"] = True
                observations.append(observed)
            finally:
                if pit is not None:
                    indexed._close(adapter, pit)
                delete_fixture_indexes(adapter, [generation])
    finally:
        adapter.close()
        print("IMPL02A_SHAPES=" + json.dumps(observations, sort_keys=True))
        print(
            "IMPL02A_OFFLINE="
            + json.dumps(
                {
                    "python": platform.python_version(),
                    "platform": platform.platform(),
                    "warmups": 3,
                    "iterations": 20,
                    "samples": timings,
                },
                sort_keys=True,
            )
        )


@pytest.mark.parametrize("schema", ["v1", "v2"])
def test_live_journey_compact_full_replay_and_driver_counts(indexing, monkeypatch, schema):
    f = indexing
    (rich if schema == "v1" else extended)(f, monkeypatch)
    settings = f["client"].app.state.settings
    monkeypatch.setattr(settings, "search_indexed_enabled", True)
    runtime = f["client"].app.state.engine
    adapter = f["client"].app.state.search_engine
    claims = verify_bearer("Bearer " + f["tokens"][0], settings)
    original_request = adapter.request
    counts = {"sql": 0, "transactions": 0, "engine": 0, "raw_decoded_bytes": 0}
    paths = {}
    calls = []

    def statement(*args):
        counts["sql"] += 1

    def begin(*args):
        counts["transactions"] += 1

    def engine_request(*args, **kwargs):
        assert runtime.pool.checkedout() == 0
        counts["engine"] += 1
        response = original_request(*args, **kwargs)
        counts["raw_decoded_bytes"] += len(response.content)
        query = kwargs.get("json") or {}
        entry = {
            "path_role": "search"
            if args[1] == "/_search"
            else "pit_close"
            if args[0] == "DELETE"
            else "pit_create",
            "raw_decoded_bytes": len(response.content),
            "status": response.status_code,
        }
        if args[1] == "/_search":
            entry["role"] = (
                "hits"
                if query.get("size", 0)
                else ("group_totals" if "groups" in query.get("aggs", {}) else "facets")
            )
            entry["partition"] = partition(from_json(response.content, allow_inf_nan=False))
        calls.append(entry)
        return response

    def measure(label, callback):
        counts.update({k: 0 for k in counts})
        calls.clear()
        result = callback()
        paths[label] = {**counts, "calls": list(calls)}
        if isinstance(result, ProfileSearchResponse):
            paths[label]["public_bytes"] = len(serialize_public(result))
        return result

    monkeypatch.setattr(adapter, "request", engine_request)
    event.listen(runtime, "before_cursor_execute", statement)
    event.listen(runtime, "begin", begin)
    try:
        for grouping in ("none", "canonical_group"):
            query = {
                "q": "shared",
                "size": 1,
                "grouping": grouping,
                "facets": ["brand"],
                "sort": {"field": "identifier", "direction": "asc"},
            }
            first = measure(
                grouping + "/first",
                lambda: indexed.run(
                    runtime, adapter, settings, claims, ProfileSearchRequest(**query)
                ),
            )
            assert first.next_cursor
            # Continuation and replay share exactly the original PIT/frozen time.
            continuation = ProfileSearchRequest(**query, cursor=first.next_cursor)
            second = measure(
                grouping + "/compact",
                lambda: indexed.run(runtime, adapter, settings, claims, continuation),
            )
            with monkeypatch.context() as compare:
                compare.setattr(indexed, "hit_fields", full_fields)
                old = measure(
                    grouping + "/full",
                    lambda: indexed.run(runtime, adapter, settings, claims, continuation),
                )
            assert second == old
            assert (
                paths[grouping + "/compact"]["sql"]
                == paths[grouping + "/full"]["sql"]
                == (6 if grouping != "none" else 5)
            )
            assert paths[grouping + "/compact"]["engine"] == paths[grouping + "/full"]["engine"]
            assert (
                paths[grouping + "/compact"]["transactions"]
                == paths[grouping + "/full"]["transactions"]
                == 2
            )
            if second.next_cursor:
                terminal = ProfileSearchRequest(**query, cursor=second.next_cursor)
                end = measure(
                    grouping + "/terminal",
                    lambda: indexed.run(runtime, adapter, settings, claims, terminal),
                )
                with monkeypatch.context() as compare:
                    compare.setattr(indexed, "hit_fields", full_fields)
                    reference = measure(
                        grouping + "/terminal-full",
                        lambda: indexed.run(runtime, adapter, settings, claims, terminal),
                    )
                assert end == reference and end.next_cursor is None
            measure(
                grouping + "/release",
                lambda: indexed.release(runtime, adapter, settings, claims, first.next_cursor),
            )
            assert paths[grouping + "/first"]["sql"] == 4
            assert paths[grouping + "/release"]["sql"] == 2
        response = search(f, {"q": "shared", "size": 4})
        assert response.status_code == 200
        assert len(response.content) == len(
            serialize_public(ProfileSearchResponse(**response.json()))
        )
    finally:
        event.remove(runtime, "before_cursor_execute", statement)
        event.remove(runtime, "begin", begin)
        print("IMPL02A_JOURNEY=" + json.dumps({"schema": schema, "paths": paths}, sort_keys=True))
