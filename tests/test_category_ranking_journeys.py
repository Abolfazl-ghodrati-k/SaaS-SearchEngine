"""Real V2 opt-in ranking, source proofs, bypass and replay without the resolver."""

import os
from uuid import UUID

import pytest
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_capability_parity import converge_item
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_indexing import indexing as indexing
from test_mutation_lifecycle import mutation
from test_projection import projection as projection
from test_publication import publication, publication_body
from test_query_correction_journeys import _generation
from test_rich_catalog import drain_fanout, ref, send, visible
from test_snapshot import auth

from search_platform.category_intelligence.contracts import (
    CatalogScope,
    CategoryNode,
    TaxonomySnapshot,
)
from search_platform.category_intelligence.profiles import ProfileProduct, build_profiles
from search_platform.category_intelligence.ranking import CategoryRankingService

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def value(response):
    assert response.status_code == 200, response.text
    return response.json()


def test_v2_ranking_freezes_decision_and_preserves_filters_and_stale_paths(
    contextual_fixture, monkeypatch
):
    f = contextual_fixture
    taxonomy = send(f, "taxonomy", "ranking-taxonomy")
    assert taxonomy.status_code == 202, taxonomy.text
    tax = visible(f, "taxonomy", "ranking-taxonomy", taxonomy.json())
    category = send(
        f,
        "category",
        "ranking-category",
        payload={
            "type": "category",
            "name": "shared item",
            "taxonomy": ref(tax),
        },
    )
    assert category.status_code == 202, category.text
    cat = visible(f, "category", "ranking-category", category.json())
    current = value(f["client"].get("/v1/canonical/entities/item/b", headers=auth(f)))
    accepted = {
        "entity": current["entity"],
        "result": {
            "head_revision": current["head_revision"],
            "domain_revision": current["domains"][0]["revision"],
        },
    }
    update = mutation(
        "replace",
        accepted,
        event="ranking-b",
        payload={
            "title": "shared item",
            "catalog": {"categories": [ref(cat)]},
        },
    )
    update["entity"] = {"type": "item", "id": "b"}
    assert post(f, update).status_code == 202
    drain_fanout(f, f["worker"])
    gen = _generation(f)
    converge_item(f, gen["generation_id"])
    app = f["client"].app.state
    payload = {"q": "shared item", "size": 1, "facet_groups": []}
    baseline = value(call(f, "/v2/search", payload))
    assert baseline["items"][0]["item_id"] == "a"
    scope = CatalogScope(
        tenant_id=f["tenants"][0],
        source_ids=("source",),
        generation_id=gen["generation_id"],
        generation_version=gen["version"],
        generation_epoch=gen["epoch"],
    )
    snapshot = TaxonomySnapshot(
        tenant_id=scope.tenant_id,
        source_ids=scope.source_ids,
        revision="ranking-test-1",
        nodes=(
            CategoryNode(
                category_id=cat["entity_id"],
                source_id="source",
                taxonomy_id=tax["entity_id"],
                incarnation=UUID(cat["incarnation"]),
                head_revision=cat["head_revision"],
                label="shared item",
            ),
        ),
    )
    bundle = build_profiles(scope, snapshot, (), corpus_revision="names-only", revision="test-1")
    service = CategoryRankingService([bundle])
    app.category_ranking = service
    app.settings.search_category_ranking_enabled = True
    adapter = app.search_engine
    settings = adapter.request(
        "GET", f"/{gen['physical_index']}/_settings", params={"flat_settings": "true"}
    ).json()[gen["physical_index"]]["settings"]
    assert settings["index.search.concurrent_segment_search.mode"] == "none"
    original = adapter.request
    bodies = []
    engine_results = []

    def observe(method, path, **kwargs):
        if path == "/_search":
            assert app.engine.pool.checkedout() == 0
            bodies.append(kwargs["json"])
        response = original(method, path, **kwargs)
        if path == "/_search":
            data = response.json()
            engine_results.append(
                {
                    "status": response.status_code,
                    "timed_out": data.get("timed_out"),
                    "shards": data.get("_shards"),
                    "error": data.get("error"),
                }
            )
        return response

    monkeypatch.setattr(adapter, "request", observe)
    response = call(f, "/v2/search", {**payload, "suggest_corrections": True})
    assert response.status_code == 200, engine_results
    ranked = value(response)
    assert ranked["items"][0]["item_id"] == "b"
    assert ranked["item_total"] == baseline["item_total"] == 2
    assert ranked["facets"] == baseline["facets"]
    assert "script_score" in str(bodies[-1]["query"])
    # Repeat the combination of global correction top_hits and nested offers.
    for _ in range(3):
        repeat = value(call(f, "/v2/search", {**payload, "suggest_corrections": True}))
        assert repeat["items"] == ranked["items"]
        assert repeat["query_correction"]["reason"] == "results_present"
    for options in (
        {"sort": {"field": "identifier", "direction": "asc"}},
        {"protected_identifiers": [{"field": "identifier", "value": "a"}]},
        {"text_mode": "all_words"},
    ):
        value(call(f, "/v2/search", {**payload, **options}))
        assert "script_score" not in str(bodies[-1]["query"])
    filtered = value(
        call(
            f,
            "/v2/search",
            {
                **payload,
                "filters": [
                    {"field": "identifier", "operator": "equals", "value": "a"},
                ],
            },
        )
    )
    assert [i["item_id"] for i in filtered["items"]] == ["a"] and filtered["item_total"] == 1
    # Neither disabling new decisions nor a replica without profiles changes an issued PIT.
    app.settings.search_category_ranking_enabled = False
    app.category_ranking = None
    more = value(call(f, "/v2/search", {"cursor": ranked["next_cursor"]}))
    assert [i["item_id"] for i in more["items"]] == ["a"]
    assert value(call(f, "/v2/search", {"cursor": ranked["next_cursor"]})) == more
    assert value(call(f, "/v2/search", payload))["items"] == baseline["items"]
    # A changed authoritative category head removes the stale profile's next boost.
    renamed = send(
        f,
        "category",
        cat["entity_id"],
        operation="replace",
        incarnation=cat["incarnation"],
        expected_head_revision=cat["head_revision"],
        payload={
            "type": "category",
            "name": "renamed category",
            "taxonomy": ref(tax),
        },
    )
    assert renamed.status_code == 202, renamed.text
    app.category_ranking = service
    app.settings.search_category_ranking_enabled = True
    assert value(call(f, "/v2/search", payload))["items"] == baseline["items"]
    assert "script_score" not in str(bodies[-1]["query"])
    with f["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                {"t": scope.tenant_id},
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize("label,query", [("پد و کیسه آب گرم", "کیسهآبگرم"), ("ادویه", "زعفرون")])
def test_v2_joined_title_retrieval_uses_one_search_and_freezes_the_spelling(
    contextual_fixture, monkeypatch, label, query
):
    f = contextual_fixture
    tax = visible(f, "taxonomy", "types", send(f, "taxonomy", "types").json())
    created = send(
        f, "category", "bags", payload={"type": "category", "name": label, "taxonomy": ref(tax)}
    )
    cat = visible(f, "category", "bags", created.json())
    gen = _generation(f)
    scope = CatalogScope(
        tenant_id=f["tenants"][0],
        source_ids=("source",),
        generation_id=gen["generation_id"],
        generation_version=gen["version"],
        generation_epoch=gen["epoch"],
    )
    snapshot = TaxonomySnapshot(
        tenant_id=scope.tenant_id,
        source_ids=scope.source_ids,
        revision="spacing-test-1",
        nodes=(
            CategoryNode(
                category_id="bags",
                source_id="source",
                taxonomy_id="types",
                incarnation=UUID(cat["incarnation"]),
                head_revision=cat["head_revision"],
                label=label,
            ),
        ),
    )
    brand = visible(f, "brand", "makers", send(f, "brand", "makers").json())
    rows = {
        "bag-1": "کیسه آب گرم طبی",
        "bag-2": "کیسه آب گرم کوچک",
        "bag-3": "کیسه آب گرم بزرگ",
        "other-type": "کیسه آب گرم کوچک",
        "other-order": "کیسه گرم آب",
    }
    if query == "زعفرون":
        rows = {k: v.replace("کیسه آب گرم", "زعفران") for k, v in rows.items()}
    products = []
    for item, title in rows.items():
        categories = () if item == "other-type" else ("bags",)
        catalog = {"brand": ref(brand)}
        if categories:
            catalog["categories"] = [ref(cat)]
        accepted = post(
            f,
            body(
                event_id="spacing-" + item,
                entity={"type": "item", "id": item},
                payload={"title": title, "catalog": catalog},
            ),
        )
        assert accepted.status_code == 202, accepted.text
        products.append(
            ProfileProduct(
                tenant_id=scope.tenant_id,
                source_id="source",
                generation_id=scope.generation_id,
                item_id=item,
                title=title,
                category_ids=categories,
            )
        )
    published = publication(
        f, 0, list(rows), publication_body(list(rows), publication_id="spacing")
    )
    assert published.status_code == 202, published.text
    drain_fanout(f, f["worker"])
    converge_item(f, gen["generation_id"])
    payload = {"q": query, "size": 2}

    def search(data):
        return value(call(f, "/v2/search", data))

    assert search(payload)["item_total"] == 0
    bundle = build_profiles(
        scope, snapshot, products, corpus_revision="products", revision="spacing"
    )
    app = f["client"].app.state
    service = CategoryRankingService([bundle])
    monkeypatch.setattr(app, "category_ranking", service)
    monkeypatch.setattr(app.settings, "search_category_ranking_enabled", True)
    adapter = app.search_engine
    original = adapter.request
    searches = []

    def record(method, path, **options):
        if path == "/_search":
            searches.append(options["json"])
        return original(method, path, **options)

    monkeypatch.setattr(adapter, "request", record)
    first = search(payload)
    assert len(searches) == 1
    assert first["item_total"] == 3
    assert first["facets"][0]["buckets"] == [{"value": "makers", "count": 3}]
    filtered = search(
        {**payload, "filters": [{"field": "identifier", "operator": "equals", "value": "bag-2"}]}
    )
    assert filtered["item_total"] == 1 and filtered["items"][0]["item_id"] == "bag-2"
    assert search({**payload, "text_mode": "all_words"})["item_total"] == 0
    app.settings.search_category_ranking_enabled = False
    app.category_ranking = None
    page = {"cursor": first["next_cursor"]}
    last = search(page)
    assert search(page) == last
    assert last["item_total"] == 3 and last["next_cursor"] is None
    assert sorted(x["item_id"] for x in first["items"] + last["items"]) == [
        "bag-1",
        "bag-2",
        "bag-3",
    ]


def test_v2_meanings_single_search_overlap_filters_and_replay(contextual_fixture, monkeypatch):
    f = contextual_fixture
    tax = visible(f, "taxonomy", "meanings", send(f, "taxonomy", "meanings").json())
    gen = _generation(f)
    scope = CatalogScope(
        tenant_id=f["tenants"][0],
        source_ids=("source",),
        generation_id=gen["generation_id"],
        generation_version=gen["version"],
        generation_epoch=gen["epoch"],
    )
    nodes, refs, products = [], {}, []
    labels = {"stylus": "قلم لمسی", "writing": "قلم نوشتاری", "brush": "قلم مو"}
    for key, label in labels.items():
        created = send(
            f, "category", key, payload={"type": "category", "name": label, "taxonomy": ref(tax)}
        )
        cat = visible(f, "category", key, created.json())
        refs[key] = ref(cat)
        nodes.append(
            CategoryNode(
                category_id=key,
                source_id="source",
                taxonomy_id="meanings",
                incarnation=UUID(cat["incarnation"]),
                head_revision=cat["head_revision"],
                label=label,
            )
        )
    snapshot = TaxonomySnapshot(
        tenant_id=scope.tenant_id,
        source_ids=scope.source_ids,
        revision="ambiguity",
        nodes=tuple(nodes),
    )
    brand = visible(f, "brand", "makers", send(f, "brand", "makers").json())
    rows = {
        f"{k}-{i}": (f"{labels[k]} مدل {i}", (k,))
        for k, count in zip(labels, (6, 4, 3), strict=True)
        for i in range(count)
    }
    rows["both"] = ("قلم لمسی", ("stylus", "writing"))
    rows["outside"] = ("جعبه قلم", ())
    for item, (title, ids) in rows.items():
        catalog = {"brand": ref(brand)}
        if ids:
            catalog["categories"] = [refs[i] for i in ids]
        accepted = post(
            f,
            body(
                event_id="mix-" + item,
                entity={"type": "item", "id": item},
                payload={"title": title, "catalog": catalog},
            ),
        )
        assert accepted.status_code == 202, accepted.text
        products.append(
            ProfileProduct(
                tenant_id=scope.tenant_id,
                source_id="source",
                generation_id=scope.generation_id,
                item_id=item,
                title=title,
                category_ids=ids,
            )
        )
    published = publication(f, 0, list(rows), publication_body(list(rows), publication_id="mix"))
    assert published.status_code == 202, published.text
    drain_fanout(f, f["worker"])
    converge_item(f, gen["generation_id"])
    bundle = build_profiles(scope, snapshot, products, corpus_revision="products", revision="mix")
    app = f["client"].app.state
    service = CategoryRankingService([bundle])
    monkeypatch.setattr(app, "category_ranking", service)
    monkeypatch.setattr(app.settings, "search_category_ranking_enabled", True)
    adapter = app.search_engine
    original = adapter.request
    searches = []

    def record(method, path, **options):
        if path == "/_search":
            searches.append(options["json"])
        return original(method, path, **options)

    monkeypatch.setattr(adapter, "request", record)

    def search(data):
        before = len(searches)
        result = value(call(f, "/v2/search", data))
        assert len(searches) == before + 1
        return result

    filtered = search(
        {
            "q": "قلم",
            "size": 3,
            "filters": [{"field": "identifier", "operator": "equals", "value": "brush-2"}],
        }
    )
    assert filtered["item_total"] == 1 and filtered["items"][0]["item_id"] == "brush-2"
    assert "meaning_0" in searches[-1]["aggs"]
    assert "category_suggestions" not in filtered
    base = {
        "q": "قلم",
        "size": 3,
        "filters": [{"field": "brand", "operator": "equals", "value": "makers"}],
    }
    combined = search(base)
    assert combined["category_suggestions"] == [
        {"category_id": "stylus", "label": "قلم لمسی", "count": 7},
        {"category_id": "writing", "label": "قلم نوشتاری", "count": 5},
        {"category_id": "brush", "label": "قلم مو", "count": 3},
    ]
    from search_platform.search import contextual

    serialize = contextual.serialize

    def limit_with_labels(data, settings):
        if "category_suggestions" in data:
            raise contextual.limit("public", 65536)
        return serialize(data, settings)

    with monkeypatch.context() as budget:
        budget.setattr(contextual, "serialize", limit_with_labels)
        reduced = search(base)
        assert "category_suggestions" not in reduced
        assert reduced["items"] == combined["items"]

    chosen = search({**base, "category_choice": "writing"})
    assert chosen["item_total"] == 5
    assert chosen["category_choice"] == "writing" and "category_suggestions" not in chosen
    assert chosen["search_explanation"]["category_scope"] is True
    assert chosen["facets"][0]["buckets"] == [{"value": "makers", "count": 5}]
    assert "meaning_0" not in searches[-1]["aggs"]
    assert {"term": {"category_ids": "writing"}} in searches[-1]["query"]["bool"]["filter"]
    excluded = search(
        {
            **base,
            "category_choice": "writing",
            "filters": [{"field": "identifier", "operator": "equals", "value": "brush-2"}],
        }
    )
    assert excluded["item_total"] == 0 and excluded["items"] == []
    for bad in ({"category_choice": "unknown"}, {"q": "قلم مو", "category_choice": "writing"}):
        before = len(searches)
        rejected = call(f, "/v2/search", {**base, **bad})
        assert (
            rejected.status_code == 422
            and rejected.json()["error"]["code"] == "FACET_CATEGORY_INVALID"
        )
        assert len(searches) == before
    app.settings.search_category_ranking_enabled = False
    app.category_ranking = None
    last = search({"cursor": chosen["next_cursor"]})
    assert last["category_choice"] == "writing" and last["next_cursor"] is None
    assert last == search({"cursor": chosen["next_cursor"]})
    assert sorted(x["item_id"] for x in chosen["items"] + last["items"]) == [
        "both",
        *(f"writing-{i}" for i in range(4)),
    ]
    assert call(f, "/v2/search", {**base, "category_choice": "writing"}).status_code == 422
    app.settings.search_category_ranking_enabled = True
    app.category_ranking = service
    restored = search(base)
    for field in ("items", "item_total", "category_suggestions", "facets"):
        assert restored[field] == combined[field]
    for size in (3, 1, 2, 4):
        app.settings.search_category_ranking_enabled = True
        app.category_ranking = service
        result = search({"q": "قلم", "size": size})
        app.settings.search_category_ranking_enabled = False
        app.category_ranking = None
        seen = []
        while True:
            assert result["item_total"] == len(rows)
            assert result["facets"][0]["buckets"] == [{"value": "makers", "count": len(rows)}]
            seen.extend(i["item_id"] for i in result["items"])
            assert len(seen) == len(set(seen))
            if not result["next_cursor"]:
                break
            page = {"cursor": result["next_cursor"]}
            result = search(page)
            if len(seen) == size:
                assert result == search(page)
        assert sorted(seen) == sorted(rows)
        assert seen[:3] == ["both", "writing-0", "brush-0"]
        assert seen[-1] == "outside"
