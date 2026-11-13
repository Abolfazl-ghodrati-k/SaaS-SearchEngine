"""Pinned-engine same-PIT selection oracle; finite shapes, no timing campaign."""

import json
import os
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest
from test_indexed_compact_hits import NOW, artifact, document, full_fields
from test_indexed_compact_live import create_fixture_index, encode, partition, winner

from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.indexing.compiled_index import construction_body
from search_platform.indexing.document import canonical_json, identity, index_name
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.candidates import freeze_time
from search_platform.search.offer_retrieval import parse_page, retrieval
from search_platform.search.profile import _parse_page, compile_query


@pytest.mark.skipif("OPENSEARCH_URL" not in os.environ, reason="real engine required")
def test_pinned_winners_same_pit_and_unchanged_root_semantics():
    adapter = OpenSearch(Settings())
    observations = []
    try:
        for schema in ("title-index-v1", "catalog-index-v1", "catalog-index-v2"):
            compiled = artifact(schema)
            name = index_name(uuid4())
            pit = None
            try:
                create_fixture_index(adapter, name, construction_body(compiled, {}))
                docs = [document(f"item-{i}", schema, 64) for i in range(4)]
                for doc in docs:
                    doc.update(lifecycle="active", searchable=True)
                if schema != "title-index-v1":
                    for i, doc in enumerate(docs):
                        for j, o in enumerate(doc["offers"]):
                            o["seller_id"] = [] if j % 3 == 0 else ["z", "a"] if j % 3 == 1 else "m"
                            o["delivery_days"] = None if j % 3 == 0 else [2, 9] if j % 3 == 1 else 5
                            if i == 1:
                                o["seller_id"] = []
                                o.pop("delivery_days", None)
                            if i == 2:
                                o["eligible"] = False
                            if i == 3 and schema == "catalog-index-v2":
                                o["commercial_verified_until"] = "2020-01-01T00:00:00Z"
                lines = []
                for doc in docs:
                    lines.extend(
                        [
                            canonical_json(
                                {
                                    "index": {
                                        "_index": name,
                                        "_id": identity("tenant", doc["item_id"]),
                                    }
                                }
                            ),
                            canonical_json(doc),
                        ]
                    )
                response = adapter.request(
                    "POST",
                    "/_bulk",
                    content=("\n".join(lines) + "\n").encode(),
                    headers={"Content-Type": "application/x-ndjson"},
                )
                assert response.status_code == 200 and not response.json()["errors"], response.text
                adapter.request("POST", f"/{name}/_refresh").raise_for_status()
                pit = adapter.request(
                    "POST", f"/{name}/_search/point_in_time", params={"keep_alive": "120s"}
                ).json()["pit_id"]
                shapes = [{}]
                if schema != "title-index-v1":
                    shapes += [
                        {"sort": {"field": field, "direction": direction}}
                        for field in ("brand", "seller_id", "delivery_days")
                        for direction in ("asc", "desc")
                    ]
                    shapes += [
                        {"filters": [{"field": "seller_id", "operator": "exists", "value": False}]},
                        {
                            "filters": [
                                {"field": "seller_id", "operator": "equals", "value": "seller"},
                                {"field": "stock_state", "operator": "equals", "value": "in_stock"},
                            ]
                        },
                    ]
                    if schema == "catalog-index-v2":
                        shapes += [{"sort": {"field": "color", "direction": "desc"}}]
                for options in shapes:
                    request = ProfileSearchRequest(q="shared", size=4, **options)
                    original, _, _ = compile_query(compiled, request, "tenant")
                    native, fields, sorts = retrieval(compiled, request, original)
                    original = freeze_time(original, NOW.isoformat())
                    native = freeze_time(native, NOW.isoformat())
                    base = {"pit": {"id": pit}, "size": 5, "track_total_hits": True}
                    full = adapter.request(
                        "POST",
                        "/_search",
                        json={**original, **base, "_source": full_fields(compiled, request)},
                        max_response_bytes=2097152,
                    )
                    optimized = adapter.request(
                        "POST",
                        "/_search",
                        json={**native, **base, "_source": fields},
                        max_response_bytes=2097152,
                    )
                    assert full.status_code == optimized.status_code == 200, (
                        full.text,
                        optimized.text,
                    )
                    reference = full.json()
                    payload = optimized.json()
                    expected = _parse_page(
                        adapter, reference, original, "tenant", 5, rich=schema != "title-index-v1"
                    )
                    actual = parse_page(adapter, payload, native, "tenant", 5, winner_sorts=sorts)
                    assert [(h["item_id"], h["order"]) for h in actual] == [
                        (h["item_id"], h["order"]) for h in expected
                    ]
                    assert payload["hits"]["total"] == reference["hits"]["total"]
                    assert [h["_score"] for h in payload["hits"]["hits"]] == [
                        h["_score"] for h in reference["hits"]["hits"]
                    ]
                    assert {h["item_id"]: h.get("selected_offer_id") for h in actual} == {
                        h["item_id"]: winner(h, compiled, request) for h in expected
                    }, (schema, options)
                    if sorts and payload["hits"]["hits"]:
                        for mutation in ("source", "identity", "sort", "offset", "count"):
                            broken = deepcopy(payload)
                            hit = broken["hits"]["hits"][0]["inner_hits"]["selected_offer"]["hits"]
                            if not hit["hits"]:
                                continue
                            inner = hit["hits"][0]
                            if mutation == "source":
                                inner["_source"] = {}
                            if mutation == "identity":
                                inner["_id"] = "foreign"
                            if mutation == "sort":
                                inner["sort"] = []
                            if mutation == "offset":
                                inner["_nested"]["offset"] = 64
                            if mutation == "count":
                                hit["total"]["value"] = 65
                            with pytest.raises(EngineFailure):
                                parse_page(adapter, broken, native, "tenant", 5, winner_sorts=sorts)
                    observations.append(
                        {
                            "schema": schema,
                            "request": options,
                            "full_bytes": len(full.content),
                            "native_bytes": len(optimized.content),
                            "partition": partition(payload),
                            "nested_within_hits": sum(
                                len(encode(h.get("inner_hits", {})))
                                for h in payload["hits"]["hits"]
                                if "inner_hits" in h
                            ),
                        }
                    )
            finally:
                if pit:
                    adapter.request("DELETE", "/_search/point_in_time", json={"pit_id": [pit]})
                adapter.request("DELETE", f"/{name}")
    finally:
        adapter.close()
    if directory := os.environ.get("IMPL02B_EVIDENCE_DIR"):
        Path(directory, "native-winner-oracle.json").write_text(
            json.dumps(observations, indent=2) + "\n"
        )
