"""Actual three-primary 3.8 builder/adapter/parser oracle, independent root sets."""

import os
from uuid import uuid4

import pytest

from search_platform.configuration.contextual_facets import compile_policy
from search_platform.configuration.lexical_registry import normalize
from search_platform.configuration.lexical_registry_compilation import (
    compile_registry,
    compiled_digest,
)
from search_platform.configuration.settings import Settings
from search_platform.contracts.contextual_facets import ContextualFacetPolicy, ContextualFirst
from search_platform.contracts.lexical_registry import LexicalRegistryCandidate
from search_platform.indexing.compiled_index import construction_body
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search.contextual_facets import aggregation, parse, resolve, scoped_query
from search_platform.search.indexed import _json


def compiled():
    return compile_registry(
        normalize(
            LexicalRegistryCandidate(
                schema_version="1.0",
                registry_id="contextual",
                revision=1,
                fields=[
                    {"name": "title", "path": "title", "type": "text", "searchable": True},
                    {
                        "name": "category",
                        "path": "category_direct_ids",
                        "type": "keyword",
                        "filterable": True,
                        "facetable": True,
                    },
                    {
                        "name": "brand",
                        "path": "brand_id",
                        "type": "keyword",
                        "filterable": True,
                        "facetable": True,
                    },
                    {
                        "name": "color",
                        "path": "attributes.value_ids",
                        "type": "keyword",
                        "attribute_key": "color",
                        "filterable": True,
                        "facetable": True,
                    },
                    {
                        "name": "seller",
                        "path": "offers.seller_id",
                        "type": "keyword",
                        "searchable": True,
                        "filterable": True,
                    },
                    {
                        "name": "stock",
                        "path": "offers.stock_state",
                        "type": "keyword",
                        "filterable": True,
                    },
                    {
                        "name": "width",
                        "path": "attributes.numeric_scaled",
                        "type": "long",
                        "attribute_key": "width",
                        "attribute_unit": "mm",
                        "attribute_scale": 2,
                        "filterable": True,
                    },
                    {
                        "name": "waterproof",
                        "path": "attributes.boolean_value",
                        "type": "boolean",
                        "attribute_key": "waterproof",
                        "filterable": True,
                        "facetable": True,
                    },
                ],
            )
        ),
        "1.1",
    )


def policy(artifact):
    return ContextualFacetPolicy.model_validate(
        {
            "schema_version": "1.0",
            "compilation_id": "contextual",
            "compiled_semantic_digest": compiled_digest(artifact),
            "revision": 1,
            "taxonomy": {
                "id": "shop",
                "revision": "1",
                "nodes": [
                    {"id": "devices", "parent": None, "priority": 1},
                    {"id": "phones", "parent": "devices", "priority": 2},
                ],
            },
            "category_field": "category",
            "global_facets": [
                {
                    "id": "category",
                    "field": "category",
                    "priority": 1,
                    "domain": {"kind": "fixed_scopes", "scope_ids": ["devices"]},
                },
                {
                    "id": "brand",
                    "field": "brand",
                    "priority": 2,
                    "domain": {"kind": "open_keyword"},
                    "initial_limit": 2,
                },
            ],
            "scopes": [
                {
                    "id": "devices",
                    "root_category_id": "devices",
                    "include_descendants": True,
                    "profile_id": "devices",
                    "attribute_filter_fields": ["color", "waterproof", "width"],
                    "facets": [
                        {
                            "id": "color",
                            "field": "color",
                            "priority": 3,
                            "domain": {"kind": "open_keyword"},
                            "initial_limit": 2,
                            "browse_size": 2,
                        },
                        {
                            "id": "waterproof",
                            "field": "waterproof",
                            "priority": 4,
                            "domain": {"kind": "fixed", "values": [True, False]},
                        },
                    ],
                    "default_facets": ["color", "waterproof"],
                }
            ],
            "default_global_facets": ["category", "brand"],
        }
    )


@pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real dependencies required")
def test_three_shard_distinct_root_oracle():
    artifact = compiled()
    raw_policy = policy(artifact).model_dump(mode="json")
    raw_policy["scopes"].append(
        {
            "id": "phones",
            "root_category_id": "phones",
            "include_descendants": False,
            "profile_id": None,
            "attribute_filter_fields": [],
            "facets": [],
            "default_facets": [],
        }
    )
    raw_policy["global_facets"][0]["domain"]["scope_ids"].append("phones")
    bundle = compile_policy(ContextualFacetPolicy.model_validate(raw_policy), artifact)
    request = ContextualFirst(q="shared", category_scopes=["devices"], explore_facets=True)
    profile, normalized, _, groups = resolve(artifact, bundle, request)
    body = scoped_query(artifact, profile, "tenant", bundle, normalized)
    settings = Settings()
    adapter = OpenSearch(settings)
    name = "sp-title-v1-" + uuid4().hex
    # Verified production mapping, test-only three-primary setting; compiler unchanged.
    mapping = construction_body(artifact, {})
    mapping["settings"]["number_of_shards"] = 3
    docs = []
    try:
        assert adapter.request("GET", "/").json()["version"]["number"] == "3.8.0"
        response = adapter.request("PUT", "/" + name, json=mapping)
        assert response.status_code == 200, response.text
        assert (
            adapter.request("GET", f"/{name}/_settings").json()[name]["settings"]["index"][
                "number_of_shards"
            ]
            == "3"
        )
        for i in range(63):
            values = ["a", "é", "ز", "😀"][i % 4 :] + ["a"]
            doc = {
                "tenant_id": "tenant" if i != 62 else "foreign",
                "item_id": str(i),
                "title": "other" if i % 7 == 0 else "shared",
                "lifecycle": "active",
                "searchable": True,
                "category_direct_ids": ["phones"] if i % 5 else ["other"],
                "brand_id": "b" + str(i % 3),
                "attributes": [{"key": "color", "kind": "categorical", "value_ids": values}] * 2
                + [
                    {"key": "wrong", "kind": "categorical", "value_ids": ["sentinel"]},
                    {"key": "waterproof", "kind": "boolean", "boolean_value": bool(i % 2)},
                ],
            }
            doc["attributes"] += [
                {
                    "key": "width",
                    "kind": "numeric",
                    "numeric_scaled": i * 100,
                    "unit": "mm",
                    "numeric_scale": 2,
                },
                {
                    "key": "width",
                    "kind": "numeric",
                    "numeric_scaled": 999999,
                    "unit": "cm",
                    "numeric_scale": 3,
                },
            ]
            if i % 11 == 0:
                doc["attributes"] = []
            else:
                doc["attributes"].append(
                    {"key": "color", "kind": "numeric", "value_ids": ["wrong-kind-sentinel"]}
                )

            def offer(seller, stock):
                return {
                    "seller_id": seller,
                    "eligible": True,
                    "stock_state": stock,
                    "valid_until": "2099-01-01T00:00:00Z",
                    "commercial_verified_until": "2099-01-01T00:00:00Z",
                    "stock_verified_until": "2099-01-01T00:00:00Z",
                }

            doc["offers"] = [
                offer("yes", "in_stock" if i % 3 else "out_of_stock"),
                offer("shared", "in_stock"),
            ]
            docs.append(doc)
            assert adapter.request(
                "PUT",
                f"/{name}/_doc/{i}",
                json=doc,
                params={"routing": "hot" if i < 53 else f"cold-{i}"},
            ).status_code in (200, 201)
        adapter.request("POST", f"/{name}/_refresh").raise_for_status()
        statistics = adapter.request(
            "GET", f"/{name}/_stats/docs", params={"level": "shards"}
        ).json()
        shard_documents = [
            entry[0]["docs"]["count"] for entry in statistics["indices"][name]["shards"].values()
        ]
        assert len(shard_documents) == 3 and max(shard_documents) > min(shard_documents)
        # Reuse real streaming search helper with an index in URL through adapter shim.
        original = adapter.request

        def routed(method, path, **kwargs):
            return original(
                method, "/" + name + "/_search" if path == "/_search" else path, **kwargs
            )

        adapter.request = routed
        expected = [
            d for d in docs if d["tenant_id"] == "tenant" and "phones" in d["category_direct_ids"]
        ]
        payload = _json(
            adapter,
            settings,
            {
                **body,
                "size": 0,
                "track_total_hits": True,
                "aggs": {f"g{i}": aggregation(g, bundle["members"]) for i, g in enumerate(groups)},
            },
        )
        assert payload["hits"]["total"] == {"value": len(expected), "relation": "eq"}
        assert payload["_shards"]["total"] == 3
        initial_payload = payload
        for i, g in enumerate(groups):
            result, after = parse(g, initial_payload["aggregations"][f"g{i}"], len(expected))

            def matches(d, value):
                if g["id"] == "category":
                    return any(c in bundle["members"][value] for c in d["category_direct_ids"])
                if g["id"] == "brand":
                    return d["brand_id"] == value
                return any(
                    a["key"] == g["id"]
                    and a["kind"] == ("categorical" if g["id"] == "color" else "boolean")
                    and (
                        value in a.get("value_ids", [])
                        if g["id"] == "color"
                        else a.get("boolean_value") is value
                    )
                    for a in d["attributes"]
                )

            for b in result["buckets"]:
                assert b["count"] == sum(matches(d, b["value"]) for d in expected)
            if g["domain"]["kind"] == "open_keyword":
                seen = [b["value"] for b in result["buckets"]]
                for _ in range(5):
                    if result["complete"]:
                        break
                    payload = _json(
                        adapter,
                        settings,
                        {
                            **body,
                            "size": 0,
                            "aggs": {
                                "g": aggregation(g, bundle["members"], after=after, more=True)
                            },
                        },
                    )
                    result, after = parse(
                        g, payload["aggregations"]["g"], len(expected), after=after, more=True
                    )
                    seen.extend(b["value"] for b in result["buckets"])
                    for b in result["buckets"]:
                        assert b["count"] == sum(matches(d, b["value"]) for d in expected)
                assert seen == sorted(set(seen), key=lambda v: v.encode())
                assert result["complete"]
        advanced = ContextualFirst(
            q="shared",
            category_scopes=["devices"],
            filters=[
                {"field": "seller", "operator": "equals", "value": "yes"},
                {"field": "stock", "operator": "equals", "value": "in_stock"},
                {"field": "color", "operator": "in", "value": ["😀", "retired"]},
                {"field": "color", "operator": "equals", "value": "é"},
                {"field": "waterproof", "operator": "equals", "value": True},
                {"field": "width", "operator": "range", "value": {"gte": 1000}},
            ],
        )
        profile, normalized, _, groups = resolve(artifact, bundle, advanced)
        advanced_body = scoped_query(artifact, profile, "tenant", bundle, normalized)
        # Independent item oracle: same qualifying offer AND every selected filter.
        selected_items = [
            d
            for d in expected
            if d["title"] == "shared"
            and any(
                o["eligible"] and o["seller_id"] == "yes" and o["stock_state"] == "in_stock"
                for o in d["offers"]
            )
            and any(
                a["key"] == "color"
                and a["kind"] == "categorical"
                and any(v in ("😀", "retired") for v in a.get("value_ids", []))
                for a in d["attributes"]
            )
            and any(
                a["key"] == "color" and a["kind"] == "categorical" and "é" in a.get("value_ids", [])
                for a in d["attributes"]
            )
            and any(
                a["key"] == "waterproof"
                and a["kind"] == "boolean"
                and a.get("boolean_value") is True
                for a in d["attributes"]
            )
            and any(
                a["key"] == "width"
                and a["kind"] == "numeric"
                and a.get("unit") == "mm"
                and a.get("numeric_scale") == 2
                and a["numeric_scaled"] >= 1000
                for a in d["attributes"]
            )
        ]
        payload = _json(
            adapter,
            settings,
            {
                **advanced_body,
                "size": 0,
                "track_total_hits": True,
                "aggs": {f"g{i}": aggregation(g, bundle["members"]) for i, g in enumerate(groups)},
            },
        )
        assert payload["hits"]["total"]["value"] == len(selected_items)
        for i, g in enumerate(groups):
            result, _ = parse(g, payload["aggregations"][f"g{i}"], len(selected_items))
            for bucket in result["buckets"] + result["selected"]:
                assert bucket["count"] == sum(matches(d, bucket["value"]) for d in selected_items)
        assert groups[2]["selected"] == ["retired", "é", "😀"]
        # Real streamed responses with volatile timing excluded make an exact
        # byte edge reproducible. These are explicit test probes, never retries.
        from search_platform.infrastructure.opensearch import EngineFailure

        stable_query = {**body, "size": 0, "track_total_hits": True}
        stable_params = {"filter_path": "hits,_shards,timed_out"}
        stable = adapter.request(
            "POST", f"/{name}/_search", json=stable_query, params=stable_params
        )
        exact_bytes = len(stable.content)
        for delta in (-1, 0, 1):
            if delta == -1:
                with pytest.raises(EngineFailure) as failure:
                    adapter.request(
                        "POST",
                        f"/{name}/_search",
                        json=stable_query,
                        params=stable_params,
                        max_response_bytes=exact_bytes + delta,
                    )
                assert failure.value.code == "ENGINE_RESPONSE_BYTE_LIMIT"
            else:
                edge = adapter.request(
                    "POST",
                    f"/{name}/_search",
                    json=stable_query,
                    params=stable_params,
                    max_response_bytes=exact_bytes + delta,
                )
                assert edge.content == stable.content
        if directory := os.environ.get("IMPL02B_EVIDENCE_DIR"):
            import json
            from pathlib import Path

            Path(directory, "three-shard-oracle.json").write_text(
                json.dumps(
                    {
                        "engine_version": "3.8.0",
                        "primary_shards": 3,
                        "primary_documents": shard_documents,
                        "root_total": len(expected),
                        "all_selected_total": len(selected_items),
                        "selected_values": groups[2]["selected"],
                        "overlapping_category_scopes": True,
                        "duplicate_nested_records": True,
                        "absent_attributes": True,
                        "wrong_kind_unit_scale": True,
                        "engine_stream_boundary_bytes": exact_bytes,
                        "engine_stream_boundary_adjacent_probes": [-1, 0, 1],
                    },
                    indent=2,
                )
                + "\n"
            )
    finally:
        adapter.request("DELETE", "/" + name)
        adapter.close()


@pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real dependencies required")
def test_finite_maximum_combined_bytes_without_timing_campaign():
    import json
    from datetime import UTC, datetime

    from test_indexed_compact_hits import document
    from test_indexed_compact_live import partition

    from search_platform.contracts.contextual_facets import ContextualFacetPolicy
    from search_platform.indexing.document import identity
    from search_platform.infrastructure.opensearch import EngineFailure
    from search_platform.search.catalog_profile import qualifying_offers
    from search_platform.search.indexed_fields import hit_fields
    from search_platform.search.profile import _parse_page
    from search_platform.search.scalable import selected_offer

    a = compiled()
    # Additional registered selectors/retained array sort, compiled normally (one shard).
    candidate = LexicalRegistryCandidate.model_validate(
        {
            "schema_version": "1.0",
            "registry_id": "bytes",
            "revision": 1,
            "fields": [
                {"name": "title", "path": "title", "type": "text", "searchable": True},
                {
                    "name": "category",
                    "path": "category_direct_ids",
                    "type": "keyword",
                    "filterable": True,
                    "facetable": True,
                },
                {
                    "name": "brand",
                    "path": "brand_id",
                    "type": "keyword",
                    "filterable": True,
                    "facetable": True,
                },
                *[
                    {
                        "name": k,
                        "path": "attributes.value_ids",
                        "type": "keyword",
                        "attribute_key": k,
                        "filterable": True,
                        "facetable": True,
                    }
                    for k in ("color", "material", "shape")
                ],
                {
                    "name": "area",
                    "path": "offers.service_area_ids",
                    "type": "keyword",
                    "filterable": True,
                    "sortable": True,
                },
            ],
        }
    )
    a = compile_registry(normalize(candidate), "1.1")
    raw = policy(compiled()).model_dump(mode="json")
    raw["compiled_semantic_digest"] = compiled_digest(a)
    values = ["v" + str(i).zfill(2) for i in range(20)]
    raw["global_facets"] = [
        {
            "id": "brand",
            "field": "brand",
            "priority": 1,
            "domain": {"kind": "fixed", "values": values},
            "initial_limit": 20,
        }
    ]
    raw["default_global_facets"] = ["brand"]
    raw["scopes"][0].update(
        attribute_filter_fields=["color", "material", "shape"],
        facets=[
            {
                "id": k,
                "field": k,
                "priority": i + 2,
                "domain": {"kind": "fixed", "values": values},
                "initial_limit": 20,
            }
            for i, k in enumerate(("color", "material", "shape"))
        ],
        default_facets=["color", "material", "shape"],
    )
    bundle = compile_policy(ContextualFacetPolicy.model_validate(raw), a)
    request = ContextualFirst(
        q="shared",
        size=100,
        category_scopes=["devices"],
        sort={"field": "area", "direction": "asc"},
        filters=[
            {"field": k, "operator": "in", "value": values[:8]}
            for k in ("brand", "color", "material", "shape")
        ],
    )
    profile, normalized, _, groups = resolve(a, bundle, request)
    body = scoped_query(a, profile, "tenant", bundle, normalized)
    adapter = OpenSearch(Settings())
    name = "sp-title-v1-" + uuid4().hex
    observations = []
    try:
        adapter.request("PUT", "/" + name, json=construction_body(a, {})).raise_for_status()
        for shape in ("short", "retained_long_arrays"):
            lines = []
            for i in range(101):
                doc = document(item=f"i{i:03}", count=64)
                doc.update(lifecycle="active", searchable=True)
                doc.update(
                    category_direct_ids=["phones"],
                    brand_id="v00",
                    attributes=[
                        {"key": k, "kind": "categorical", "value_ids": values}
                        for k in ("color", "material", "shape")
                    ],
                )
                for offer in doc["offers"]:
                    offer["service_area_ids"] = (
                        ["a"]
                        if shape == "short"
                        else ["x" * (128 - len(str(j))) + str(j) for j in range(32)]
                    )
                lines.extend(
                    [
                        json.dumps(
                            {"index": {"_index": name, "_id": identity("tenant", doc["item_id"])}}
                        ),
                        json.dumps(doc),
                    ]
                )
            response = adapter.request(
                "POST",
                "/_bulk",
                content=("\n".join(lines) + "\n").encode(),
                headers={"Content-Type": "application/x-ndjson"},
            )
            assert response.status_code == 200 and not response.json()["errors"]
            adapter.request("POST", "/" + name + "/_refresh").raise_for_status()
            query = {
                **body,
                "size": 101,
                "track_total_hits": True,
                "_source": hit_fields(a, profile),
                "aggs": {f"g{i}": aggregation(g, bundle["members"]) for i, g in enumerate(groups)},
            }
            cap = min(Settings().search_batch_bytes, Settings().search_memory_bytes // 64)
            if shape == "retained_long_arrays":
                with pytest.raises(EngineFailure) as e:
                    adapter.request(
                        "POST", "/" + name + "/_search", json=query, max_response_bytes=cap
                    )
                assert e.value.code == "ENGINE_RESPONSE_BYTE_LIMIT"
                observations.append(
                    {"shape": shape, "outcome": e.value.code, "limit": cap, "attempts": 1}
                )
            else:
                response = adapter.request(
                    "POST", "/" + name + "/_search", json=query, max_response_bytes=cap
                )
                assert response.status_code == 200, response.text[:100]
                payload = response.json()
                hits = _parse_page(adapter, payload, body, "tenant", 101, rich=True)
                assert len(hits) == 101 and payload["hits"]["total"]["value"] == 101
                for i, g in enumerate(groups):
                    result, _ = parse(g, payload["aggregations"][f"g{i}"], 101)
                    assert len(result["buckets"]) == 20 and len(result["selected"]) == 8
                    for b in result["buckets"]:
                        assert b["count"] == (
                            101 if g["id"] != "brand" or b["value"] == "v00" else 0
                        )
                assert (
                    selected_offer(
                        hits[0],
                        qualifying_offers(hits[0], a, profile, datetime.now(UTC)),
                        next(f for f in a.sort_contract.fields if f.name == "area"),
                        profile,
                    )
                    == "offer-001"
                )
                observations.append(
                    {
                        "shape": shape,
                        "decoded_bytes": len(response.content),
                        "partition": partition(payload),
                        "attempts": 1,
                        "hits": 101,
                        "offers": 64,
                        "ordinary_buckets": 80,
                        "selected_buckets": 32,
                    }
                )
        directory = os.environ.get("IMPL02B_EVIDENCE_DIR")
        if directory:
            from pathlib import Path

            Path(directory, "finite-shapes.json").write_text(
                json.dumps(observations, indent=2) + "\n"
            )
    finally:
        adapter.request("DELETE", "/" + name)
        adapter.close()
