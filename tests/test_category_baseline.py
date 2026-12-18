"""Source fidelity, taxonomy identity, capture pinning and paired-baseline guards."""

import csv
import hashlib

# Qualification modules run from the repository root, outside the installed package.
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qualification.relevance import category_baseline as baseline
from qualification.relevance import category_evidence as evidence
from qualification.relevance import import_public_catalog as importer
from qualification.relevance.import_large_public_catalog import select_products
from scripts.build_experiment_fixture import Api
from search_platform.evaluation.contracts import RankedQuery, Run
from search_platform.indexing.document import identity


@pytest.fixture
def source(tmp_path, monkeypatch):
    rows = [
        {
            "id": "1",
            "title_fa": "کفش مشکی",
            "Brand": "برند",
            "sub_category": "clothe",
            "Category1": "کفش",
            "Category2": "ورزشی",
        },
        {
            "id": "2",
            "title_fa": "قلم قرمز",
            "Brand": "",
            "sub_category": "stationary",
            "Category1": "قلم",
            "Category2": "ورزشی",
        },
        {
            "id": "3",
            "title_fa": "محصول بدون دسته",
            "Brand": "",
            "sub_category": "",
            "Category1": "",
            "Category2": "",
        },
    ]
    path = tmp_path / "source.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    monkeypatch.setattr(importer, "SOURCE_SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    products = [
        {
            "item_id": "dk-" + r["id"],
            "title": r["title_fa"],
            "identifiers": ["DKP-" + r["id"]],
            "brand": "brand-1",
            "attributes": {"brand": r["Brand"] or "متفرقه"},
        }
        for r in rows
    ]
    return path, products


def test_source_join_keeps_identifiers_and_does_not_invent_title_attributes(source):
    path, products = source
    result = evidence.enrich_products(path, products)
    assert result[0]["identifiers"] == ["DKP-1"]
    assert [n["label"] for n in result[0]["source_category_paths"][0]] == ["clothe", "کفش", "ورزشی"]
    assert {a["key"] for a in result[0]["source_attributes"]} == {
        "source_department",
        "source_category",
        "source_category_2",
        "brand",
    }
    assert result[2]["source_category_paths"] == result[2]["source_attributes"] == []
    assert "source_category_paths" not in products[0]
    assert evidence.category_nodes(result[0])[-1][0] != evidence.category_nodes(result[1])[-1][0]


def test_source_join_rejects_changed_source_and_missing_or_duplicate_products(source):
    path, products = source
    with pytest.raises(ValueError, match="Duplicate"):
        evidence.enrich_products(path, products + products[:1])
    with pytest.raises(ValueError, match="missing"):
        evidence.enrich_products(path, [products[0] | {"item_id": "dk-404"}])
    path.write_text(path.read_text() + "\n")
    with pytest.raises(ValueError, match="pinned"):
        evidence.enrich_products(path, products)


def test_multiple_source_paths_and_conflicting_titles_are_preserved_and_reported(
    source, monkeypatch
):
    path, products = source
    rows = list(csv.DictReader(path.open()))
    rows.extend(
        [rows[0], rows[0] | {"sub_category": "toys"}, rows[0] | {"title_fa": "عنوان متفاوت"}]
    )
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    monkeypatch.setattr(importer, "SOURCE_SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    product = evidence.enrich_products(path, products)[0]
    assert len(product["source_category_paths"]) == len(evidence.direct_ids(product)) == 2
    assert product["source_title_conflicts"] == ["عنوان متفاوت"]
    department = next(a for a in product["source_attributes"] if a["key"] == "source_department")
    assert department["kind"] == "categorical"
    assert department["labels"] == ["clothe", "toys"]
    registered = {}

    def register(api, credential, kind, identifier, payload):
        registered[identifier] = (kind, payload)
        return {"id": identifier, "incarnation": str(uuid4())}

    monkeypatch.setattr(evidence, "family", register)
    refs = evidence.prepare_references(None, {}, [product])
    catalog = evidence.item_catalog(product, refs)
    assert len(catalog["categories"]) == 2
    for path in product["source_category_paths"]:
        nodes = evidence.path_nodes(path)
        assert registered[nodes[0][0]][1]["parent"] is None
        assert registered[nodes[-1][0]][1]["parent"] == refs[nodes[-2][0]]


def test_sample_membership_is_identical_for_old_and_enriched_variants(source):
    path, products = source
    selected = select_products(path, products[:1], 3)
    rich = evidence.enrich_products(path, selected)
    assert [(p["item_id"], p["title"]) for p in selected] == [
        (p["item_id"], p["title"]) for p in rich
    ]
    with pytest.raises(ValueError, match="exceed"):
        select_products(path, products, 3)


def coverage_fixture(product):
    nodes = evidence.category_nodes(product)
    refs = {identifier: {"id": identifier, "incarnation": str(uuid4())} for identifier, _ in nodes}
    catalog = evidence.item_catalog(product, refs) | {"identifiers": product["identifiers"]}
    projected = catalog | {
        "category_direct_ids": [nodes[-1][0]],
        "category_ids": sorted(n[0] for n in nodes),
    }
    snapshot = {"tenant_id": "t", "source_id": "s", "index_name": "owned-index"}
    incarnation = str(uuid4())
    material = {
        "metadata": {"title": product["title"]},
        "catalog": projected,
        "tenant_id": "t",
        "item_id": product["item_id"],
        "incarnation": incarnation,
    }
    row = {
        "item_id": product["item_id"],
        "lifecycle": "active",
        "metadata": {"title": product["title"], "catalog": catalog},
        "document": material,
        "content_hash": evidence.fingerprint(material),
        "incarnation": incarnation,
        "head_revision": 1,
        "projection_revision": 1,
    }
    doc = {
        "title": product["title"],
        **projected,
        "tenant_id": "t",
        "source_id": "s",
        "item_id": product["item_id"],
        "searchable": True,
        "incarnation": incarnation,
        "canonical_revision": 1,
        "projection_revision": 1,
        "projection_hash": row["content_hash"],
    }

    class Connection:
        def execute(self, query, parameters):
            if "count(*)" in str(query):
                return SimpleNamespace(scalar_one=lambda: 1)
            return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: [row]))

    class Engine:
        def request(self, method, path, **kwargs):
            payload = (
                {"_shards": {"failed": 0}, "count": 1}
                if path.endswith("_count")
                else {
                    "docs": [
                        {
                            "_id": identity("t", product["item_id"]),
                            "_index": "owned-index",
                            "found": True,
                            "_source": doc,
                        }
                    ]
                }
            )
            return httpx.Response(200, json=payload, request=httpx.Request(method, "http://test"))

    return SimpleNamespace(connect=lambda: nullcontext(Connection())), Engine(), snapshot, row, doc


@pytest.mark.parametrize("corruption", [None, "label", "parent", "incarnation"])
def test_taxonomy_audit_checks_source_labels_and_parent_references(source, corruption):
    path, products = source
    product = evidence.enrich_products(path, products)[0]
    taxonomy = {"id": "p5-source-taxonomy", "incarnation": str(uuid4())}
    refs = {"taxonomy": taxonomy}
    rows = []
    parent = None
    for identifier, node in evidence.category_nodes(product):
        refs[identifier] = {"id": identifier, "incarnation": str(uuid4())}
        rows.append(
            {
                "entity_id": identifier,
                "incarnation": refs[identifier]["incarnation"],
                "lifecycle": "active",
                "name": node["label"],
                "parent": parent,
                "taxonomy": taxonomy,
            }
        )
        parent = refs[identifier]
    if corruption == "label":
        rows[-1]["name"] = "wrong label"
    elif corruption == "parent":
        rows[-1]["parent"] = None
    elif corruption == "incarnation":
        rows[-1]["incarnation"] = str(uuid4())

    class Connection:
        def execute(self, query, parameters):
            return SimpleNamespace(
                mappings=lambda: SimpleNamespace(
                    one=lambda: {
                        "entity_id": taxonomy["id"],
                        "incarnation": taxonomy["incarnation"],
                        "lifecycle": "active",
                    },
                    all=lambda: rows,
                )
            )

    admin = SimpleNamespace(connect=lambda: nullcontext(Connection()))
    snapshot = {"tenant_id": "t", "source_id": "s", "category_references": refs}
    if corruption:
        with pytest.raises(ValueError):
            evidence.audit_taxonomy(admin, snapshot, [product])
    else:
        assert evidence.audit_taxonomy(admin, snapshot, [product])["category_nodes"] == 3


@pytest.mark.parametrize(
    "corruption", [None, "attributes", "ancestry", "hash", "tenant", "revision"]
)
def test_full_coverage_detects_dropped_stale_or_foreign_evidence(source, corruption):
    path, products = source
    product = evidence.enrich_products(path, products)[0]
    admin, engine, snapshot, row, doc = coverage_fixture(product)
    if corruption == "attributes":
        doc["attributes"] = []
    elif corruption == "ancestry":
        doc["category_ids"] = []
    elif corruption == "hash":
        row["content_hash"] = "sha256:" + "0" * 64
    elif corruption == "tenant":
        doc["tenant_id"] = "foreign"
    elif corruption == "revision":
        doc["projection_revision"] = 0
    if corruption:
        with pytest.raises(ValueError):
            evidence.audit_coverage(admin, engine, snapshot, [product], preserved=True)
    else:
        report = evidence.audit_coverage(admin, engine, snapshot, [product], preserved=True)
        assert report["layers"]["indexed"]["with_categories"] == 1
        assert len(set(report["evidence_sha256"].values())) == 1


def test_capture_uses_default_matching_preserves_exact_constraints_and_releases_context(source):
    path, products = source
    dataset = baseline.collection(
        evidence.enrich_products(path, products),
        {"tenant_id": "t", "source_id": "s", "evaluation_time": "2026-12-11T00:00:00Z"},
    )
    dataset.queries = dataset.queries[-1:]
    calls = []

    def respond(request):
        import json

        body = json.loads(request.content)
        calls.append((request.url.path, body))
        if request.url.path.endswith("release"):
            return httpx.Response(204)
        return httpx.Response(
            200,
            json={
                "generation_id": "g",
                "policy": {"digest": "p"},
                "compiled_semantic_digest": "c",
                "item_total": 1,
                "items": [{"item_id": "dk-1"}],
                "context": {"token": "ctx"},
            },
        )

    with httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond)) as client:
        api = Api(client, None, float("inf"))
        api.refresh = lambda credential: None
        results, _, _ = baseline.capture(
            api, {"access_token": "fixture"}, dataset, {"generation_id": "g"}
        )
    assert results[0].status == "ok"
    assert "text_mode" not in calls[0][1]
    assert calls[0][1]["protected_identifiers"] == [{"field": "sku", "value": "DKP-1"}]
    assert calls[-1] == ("/v2/search/contexts/release", {"context": "ctx"})


def test_pair_rejects_changed_inputs_configuration_and_failed_searches():
    def run(status="ok"):
        return Run(
            schema_version="1.0",
            run_id="fixture",
            context_sha256="sha256:" + "a" * 64,
            tenant_id="t",
            source_id="s",
            engine="lexical",
            engine_revision="r",
            configuration_revision="c",
            index_generation="g",
            depth=200,
            queries=[
                RankedQuery(
                    query_id="q",
                    status=status,
                    exhausted=status == "ok",
                    error="failure" if status == "error" else None,
                )
            ],
        )

    old = {"comparison_sha256": "a", "configuration": ["c"], "preserve_catalog": False}
    new = old | {"preserve_catalog": True}
    assert baseline.compare_pair(old, new, run(), run())["unchanged_rankings"] == 1
    for changed in (new | {"comparison_sha256": "b"}, new | {"configuration": ["other"]}):
        with pytest.raises(ValueError):
            baseline.compare_pair(old, changed, run(), run())
    with pytest.raises(ValueError, match="Failed"):
        baseline.compare_pair(old, new, run(), run("error"))
