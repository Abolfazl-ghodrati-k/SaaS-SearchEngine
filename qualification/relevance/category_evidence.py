"""Source-backed catalog evidence and full-layer auditing for the P5 benchmark.

This module preserves supplied values. It never infers categories, colors or sizes
from titles. Category IDs include their source field and complete ancestor path.
"""

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from sqlalchemy import text

from scripts.build_experiment_fixture import family
from search_platform.contracts.catalog import ItemCatalog
from search_platform.indexing.document import canonical_json, identity

CATEGORY_FIELDS = (
    ("sub_category", "source_department"),
    ("Category1", "source_category"),
    ("Category2", "source_category_2"),
)


def fingerprint(value: object) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode()).hexdigest()


def path_nodes(nodes: list[dict]) -> list[tuple[str, dict]]:
    path = []
    result = []
    for node in nodes:
        path.append(node)
        result.append(("p5-category-" + fingerprint(path)[7:31], node))
    return result


def category_nodes(product: dict) -> list[tuple[str, dict]]:
    return list(
        {
            identifier: node
            for path in product.get("source_category_paths", [])
            for identifier, node in path_nodes(path)
        }.items()
    )


def direct_ids(product: dict) -> list[str]:
    return sorted(
        {path_nodes(path)[-1][0] for path in product.get("source_category_paths", []) if path}
    )


def enrich_products(path: Path, products: list[dict]) -> list[dict]:
    """Join selected IDs back to pinned source rows without changing selection."""
    # Local import keeps the historical selector independent of this extension.
    from qualification.relevance.import_public_catalog import SOURCE_SHA256, clean

    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SOURCE_SHA256:
            raise ValueError("Category evidence must use the pinned public source")
    selected = {p["item_id"]: p for p in products}
    if len(selected) != len(products):
        raise ValueError("Duplicate selected product IDs")
    evidence, conflicts = {}, {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            item = "dk-" + row["id"]
            if item not in selected:
                continue
            if clean(row["title_fa"]) != selected[item]["title"]:
                conflicts.setdefault(item, set()).add(clean(row["title_fa"]))
                continue
            categories, attributes = [], []
            for field, attribute in CATEGORY_FIELDS:
                value = clean(row.get(field))
                if not value:
                    continue
                if len(value) > 256 or any(ord(c) < 32 for c in value):
                    raise ValueError("Source category exceeds the catalog contract")
                categories.append({"field": field, "label": value})
                attributes.append({"key": attribute, "kind": "text", "text": value})
            brand = clean(row.get("Brand"))
            if brand and len(brand) <= 256 and "\x00" not in brand:
                attributes.append({"key": "brand", "kind": "text", "text": brand})
            candidate = (categories, attributes)
            if candidate not in evidence.setdefault(item, []):
                evidence[item].append(candidate)
    if evidence.keys() != selected.keys():
        raise ValueError("Selected products are missing from the source")
    result = []
    for product in products:
        records = evidence[product["item_id"]]
        paths = sorted({canonical_json(path) for path, _ in records if path})
        if len(paths) > 32:
            raise ValueError("Source category assignments exceed the catalog contract")
        values = {}
        for _, attributes in records:
            for attribute in attributes:
                values.setdefault(attribute["key"], set()).add(attribute["text"])
        attributes = []
        for key, choices in sorted(values.items()):
            labels = sorted(choices)
            if len(labels) == 1:
                attributes.append({"key": key, "kind": "text", "text": labels[0]})
            else:
                attributes.append(
                    {
                        "key": key,
                        "kind": "categorical",
                        "labels": labels,
                        "value_ids": ["source-" + fingerprint([key, v])[7:31] for v in labels],
                    }
                )
        result.append(
            product
            | {
                "source_category_paths": [json.loads(path) for path in paths],
                "source_attributes": attributes,
                "source_title_conflicts": sorted(conflicts.get(product["item_id"], [])),
            }
        )
    return result


def prepare_references(api, credential: dict, products: list[dict], existing=None) -> dict:
    references = json.loads(json.dumps(existing or {}))
    if "taxonomy" not in references:
        references["taxonomy"] = family(
            api, credential, "taxonomy", "p5-source-taxonomy", {"name": "Digikala source taxonomy"}
        )
    for product in products:
        for path in product.get("source_category_paths", []):
            parent = None
            for identifier, node in path_nodes(path):
                if identifier not in references:
                    references[identifier] = family(
                        api,
                        credential,
                        "category",
                        identifier,
                        {
                            "name": node["label"],
                            "taxonomy": references["taxonomy"],
                            "parent": parent,
                        },
                    )
                parent = references[identifier]
    return references


def item_catalog(product: dict, references: dict) -> dict:
    return ItemCatalog.model_validate(
        {
            "categories": [references[identifier] for identifier in direct_ids(product)],
            "attributes": product.get("source_attributes", []),
        }
    ).model_dump(mode="json", include={"categories", "attributes"})


def audit_taxonomy(admin, snapshot: dict, products: list[dict]) -> dict:
    references = snapshot["category_references"]
    expected = {}
    for product in products:
        for path in product.get("source_category_paths", []):
            parent = None
            for identifier, node in path_nodes(path):
                expected[identifier] = (node["label"], parent)
                parent = references[identifier]
    parameters = {"tenant": snapshot["tenant_id"], "source": snapshot["source_id"]}
    with admin.connect() as connection:
        taxonomy = (
            connection.execute(
                text("""SELECT entity_id,incarnation::text,lifecycle
            FROM platform.catalog_identity WHERE tenant_id=:tenant AND source_id=:source
              AND entity_type='taxonomy' AND entity_id='p5-source-taxonomy'"""),
                parameters,
            )
            .mappings()
            .one()
        )
        if (
            taxonomy["lifecycle"] != "active"
            or {"id": taxonomy["entity_id"], "incarnation": taxonomy["incarnation"]}
            != references["taxonomy"]
        ):
            raise ValueError("Source taxonomy is unavailable or has changed incarnation")
        rows = (
            connection.execute(
                text("""SELECT i.entity_id,i.incarnation::text,i.lifecycle,
              c.name,c.parent,c.taxonomy FROM platform.catalog_identity i
            JOIN platform.catalog_category c USING(tenant_id,source_id,entity_type,entity_id)
            WHERE i.tenant_id=:tenant AND i.source_id=:source AND i.entity_type='category'"""),
                parameters,
            )
            .mappings()
            .all()
        )
    if {r["entity_id"] for r in rows} != expected.keys():
        raise ValueError("Canonical category membership differs from source paths")
    for row in rows:
        identifier = row["entity_id"]
        if (
            row["lifecycle"] != "active"
            or (row["name"], row["parent"]) != expected[identifier]
            or row["taxonomy"] != references["taxonomy"]
            or references[identifier] != {"id": identifier, "incarnation": row["incarnation"]}
        ):
            raise ValueError(
                "Canonical category labels, ancestry or incarnation differ from source"
            )
    return {"category_nodes": len(expected), "source_paths_sha256": fingerprint(expected)}


def audit_coverage(admin, engine, snapshot: dict, products: list[dict], *, preserved: bool) -> dict:
    """Compare every expected item with canonical, materialized and indexed facts."""
    expected = {p["item_id"]: p for p in products}
    if len(expected) != len(products):
        raise ValueError("Coverage input contains duplicate products")
    counters = {layer: Counter() for layer in ("source", "canonical", "materialized", "indexed")}
    fields = Counter()
    for product in products:
        counters["source"]["products"] += 1
        counters["source"]["with_categories"] += bool(category_nodes(product))
        counters["source"]["with_attributes"] += bool(product.get("source_attributes"))
        fields.update(a["key"] for a in product.get("source_attributes", []))
    hashes = {layer: hashlib.sha256() for layer in ("canonical", "materialized", "indexed")}
    parameters = {"tenant": snapshot["tenant_id"], "source": snapshot["source_id"]}
    with admin.connect() as connection:
        count = connection.execute(
            text("SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:tenant"), parameters
        ).scalar_one()
        if count != len(products):
            raise ValueError("Canonical product count differs from the frozen sample")
        for start in range(0, len(products), 500):
            batch = products[start : start + 500]
            rows = (
                connection.execute(
                    text("""SELECT c.item_id,c.lifecycle,c.metadata,c.incarnation::text,
                        c.head_revision,c.projection_revision,m.document,m.content_hash
                  FROM platform.canonical_item c JOIN platform.item_materialization m
                    ON m.placement_bucket=c.placement_bucket AND m.tenant_id=c.tenant_id
                    AND m.item_id=c.item_id
                  WHERE c.tenant_id=:tenant AND c.source_id=:source AND c.item_id=ANY(:ids)
                    AND m.state='complete' AND m.indexing_state='indexed'
                    AND (m.incarnation,m.source_head_revision,m.source_domain_revision,m.projection_revision)
                      =(c.incarnation,c.head_revision,c.domain_revision,c.projection_revision)"""),
                    parameters | {"ids": [p["item_id"] for p in batch]},
                )
                .mappings()
                .all()
            )
            by_item = {r["item_id"]: r for r in rows}
            response = engine.request(
                "POST",
                f"/{snapshot['index_name']}/_mget",
                json={"ids": [identity(snapshot["tenant_id"], p["item_id"]) for p in batch]},
            )
            response.raise_for_status()
            docs = response.json()["docs"]
            if len(by_item) != len(batch) or len(docs) != len(batch):
                raise ValueError("Coverage audit received incomplete product evidence")
            for product, hit in zip(batch, docs, strict=True):
                item = product["item_id"]
                row = by_item[item]
                if (
                    hit.get("_id") != identity(snapshot["tenant_id"], item)
                    or hit.get("_index") != snapshot["index_name"]
                    or not hit.get("found")
                ):
                    raise ValueError("Coverage audit received a missing or foreign engine document")
                doc = hit["_source"]
                if (doc["tenant_id"], doc["source_id"], doc["item_id"], doc["searchable"]) != (
                    snapshot["tenant_id"],
                    snapshot["source_id"],
                    item,
                    True,
                ):
                    raise ValueError("Indexed coverage ownership does not match the sample")
                nodes = category_nodes(product) if preserved else []
                direct = direct_ids(product) if preserved else []
                ancestors = sorted(n[0] for n in nodes)
                attributes = product.get("source_attributes", []) if preserved else []
                canonical = row["metadata"].get("catalog", {})
                material = row["document"]["catalog"]
                if (
                    fingerprint(row["document"]) != row["content_hash"]
                    or row["lifecycle"] != "active"
                    or (
                        doc["incarnation"],
                        doc["canonical_revision"],
                        doc["projection_revision"],
                        doc["projection_hash"],
                    )
                    != (
                        row["incarnation"],
                        row["head_revision"],
                        row["projection_revision"],
                        row["content_hash"],
                    )
                    or (
                        row["document"]["tenant_id"],
                        row["document"]["item_id"],
                        row["document"]["incarnation"],
                    )
                    != (snapshot["tenant_id"], item, row["incarnation"])
                ):
                    raise ValueError("Materialization is not current canonical evidence")
                facts = {
                    "canonical": (
                        row["metadata"]["title"],
                        canonical.get("identifiers", []),
                        sorted(r["id"] for r in canonical.get("categories", [])),
                        canonical.get("attributes", []),
                    ),
                    "materialized": (
                        row["document"]["metadata"]["title"],
                        material.get("identifiers", []),
                        material.get("category_direct_ids", []),
                        material.get("attributes", []),
                    ),
                    "indexed": (
                        doc["title"],
                        doc.get("identifiers", []),
                        doc.get("category_direct_ids", []),
                        doc.get("attributes", []),
                    ),
                }
                for layer, actual in facts.items():
                    if actual != (product["title"], product["identifiers"], direct, attributes):
                        raise ValueError(f"Source evidence differs in {layer} for {item}")
                    counters[layer]["products"] += 1
                    counters[layer]["with_categories"] += bool(direct)
                    counters[layer]["with_attributes"] += bool(attributes)
                    hashes[layer].update(canonical_json([item, actual]).encode() + b"\n")
                if any(value.get("category_ids", []) != ancestors for value in (material, doc)):
                    raise ValueError("Indexed category ancestry differs from the source path")
    response = engine.request(
        "POST",
        f"/{snapshot['index_name']}/_count",
        json={
            "query": {
                "bool": {
                    "filter": [
                        {"term": {"tenant_id": snapshot["tenant_id"]}},
                        {"term": {"searchable": True}},
                    ]
                }
            }
        },
    )
    response.raise_for_status()
    payload = response.json()
    if payload["_shards"]["failed"] or payload["count"] != len(products):
        raise ValueError("Actual searchable index count differs from the sample")
    return {
        "passed": True,
        "preserved": preserved,
        "layers": {k: dict(v) for k, v in counters.items()},
        "source_attribute_coverage": dict(fields),
        "multiple_category_paths_products": sum(
            len(p.get("source_category_paths", [])) > 1 for p in products
        ),
        "conflicting_source_titles_products": sum(
            bool(p.get("source_title_conflicts")) for p in products
        ),
        "structured_color_products": fields["color"],
        "structured_size_products": fields["size"],
        "evidence_sha256": {k: "sha256:" + v.hexdigest() for k, v in hashes.items()},
    }
