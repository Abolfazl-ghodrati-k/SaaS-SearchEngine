"""Real engine evidence for the score cap, eligibility and search-after order."""

import os
from uuid import uuid4

import pytest
from test_category_lexical_resolver import catalog
from test_category_ranking import select

from search_platform.category_intelligence.ranking import apply_boost
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.opensearch import OpenSearch

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def test_real_score_formula_preserves_matches_filters_and_complete_pagination():
    adapter = OpenSearch(Settings())
    name = "p5-category-ranking-" + uuid4().hex
    body = {
        "query": {
            "bool": {
                "should": [
                    {"match": {"title": "shoe"}},
                    {"match": {"title": {"query": "red", "boost": 1000}}},
                ],
                "minimum_should_match": 1,
                "filter": [{"term": {"tenant_id": "tenant-a"}}],
            }
        },
        "sort": [{"_score": "desc"}, {"item_id": "asc"}],
    }
    try:
        created = adapter.request(
            "PUT",
            "/" + name,
            json={
                "settings": {"number_of_shards": 1, "number_of_replicas": 0},
                "mappings": {
                    "properties": {
                        "title": {"type": "text"},
                        "tenant_id": {"type": "keyword"},
                        "item_id": {"type": "keyword"},
                        "category_ids": {"type": "keyword"},
                    }
                },
            },
        )
        assert created.status_code == 200
        for item, title, categories, tenant in (
            ("a", "red spice", ["pens"], "tenant-a"),
            ("b", "shoe red", ["shoes", "sneakers"], "tenant-a"),
            ("c", "unrelated", ["sneakers"], "tenant-a"),
            ("d", "shoe", ["sneakers"], "other"),
            ("e", "shoe white", ["sneakers"], "tenant-a"),
            ("f", "red", [], "tenant-a"),
        ):
            response = adapter.request(
                "PUT",
                f"/{name}/_doc/{item}",
                json={
                    "tenant_id": tenant,
                    "item_id": item,
                    "title": title,
                    "category_ids": categories,
                },
            )
            assert response.status_code == 201
        assert adapter.request("POST", f"/{name}/_refresh").status_code == 200

        def search(query, **options):
            r = adapter.request("POST", f"/{name}/_search", json={**query, **options})
            assert r.status_code == 200, r.text
            return r.json()["hits"]

        baseline = search(body)
        boosted_body = apply_boost(body, select(catalog()))
        ranked = search(boosted_body)
        assert baseline["total"] == ranked["total"] == {"value": 4, "relation": "eq"}
        raw = {h["_id"]: h["_score"] for h in baseline["hits"]}
        assert {h["_id"] for h in ranked["hits"]} == set(raw) == {"a", "b", "e", "f"}
        for hit in ranked["hits"]:
            addition = 1.0 if hit["_id"] in ("b", "e") else 0
            score = raw[hit["_id"]]
            assert hit["_score"] == pytest.approx(0.5 * score / (1 + score) + addition, abs=1e-6)
        assert [h["_id"] for h in ranked["hits"]].index("b") < [
            h["_id"] for h in ranked["hits"]
        ].index("a")
        order = [h["_id"] for h in ranked["hits"]]
        assert order[:2] == ["b", "e"]
        assert raw["a"] > raw["e"]  # A strong modifier match must not outrank the product type.
        seen, after = [], None
        while True:
            page = search(boosted_body, size=1, **({"search_after": after} if after else {}))[
                "hits"
            ]
            if not page:
                break
            seen.append(page[0]["_id"])
            after = page[0]["sort"]
        assert seen == [h["_id"] for h in ranked["hits"]]
        filtered = {
            **boosted_body,
            "query": {
                "bool": {
                    **boosted_body["query"]["bool"],
                    "filter": [{"term": {"item_id": "a"}}],
                }
            },
        }
        assert [h["_id"] for h in search(filtered)["hits"]] == ["a"]
    finally:
        adapter.request("DELETE", "/" + name)
        adapter.close()
