"""Measure redundant identity hashing without changing canonical serialization."""

import argparse
import hashlib
import statistics
import time
from pathlib import Path

from common import ROOT, admin_engine, load_state, save
from sqlalchemy import text

from search_platform.catalog.projection import OFFER_TYPES_V1, ROOT_TYPES, ROOT_TYPES_V1
from search_platform.indexing import document
from search_platform.search.profile import _same_json


def candidate(catalog, tenant, item, source, schema, grouping):
    body = catalog or {}
    roots = ROOT_TYPES if schema == "catalog-index-v2" else ROOT_TYPES_V1
    result = {
        key: value
        for key, value in body.items()
        if key in roots or key == "offers" or schema == "catalog-index-v2" and key == "attributes"
    }
    if schema == "catalog-index-v1" and "offers" in result:
        result["offers"] = [
            {key: value for key, value in offer.items() if key in OFFER_TYPES_V1}
            for offer in result["offers"]
        ]
    result["catalog_dependencies"] = body.get("dependencies", [])
    if source is not None:
        result.setdefault("source_id", source)
    result.setdefault("source_priority", 0)
    result.setdefault("catalog_offer_set_revision", 0)
    if grouping is not None:
        result["group_key"] = document.grouping_key(result, tenant, item, grouping)
    elif "group_key" not in result:
        result["group_key"] = "item:" + document.identity(tenant, item)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--repeats", type=int, default=15)
    args = parser.parse_args()
    output = f"catalog-fields-{args.label}.json"
    assert ROOT.name == "remediation" and not (ROOT / output).exists()
    report = {
        "scope": "Codec-independent field assembly microbenchmark, first5000 current active products per tenant; concurrent S3 preparation; not HTTP/load qualification",
        "helper_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "source_sha256": hashlib.sha256(Path(document.__file__).read_bytes()).hexdigest(),
        "reports": [],
        "completed": False,
    }
    engine = admin_engine()
    try:
        for customer in load_state()["customers"]:
            with engine.connect() as connection:
                rows = list(
                    connection.execute(
                        text("""SELECT c.item_id,c.source_id,m.document->'catalog' AS catalog
                      FROM platform.canonical_item c JOIN platform.item_materialization m
                      USING(placement_bucket,tenant_id,item_id)
                      WHERE c.tenant_id=:tenant AND c.source_id=:source AND c.lifecycle='active'
                        AND c.incarnation=m.incarnation AND c.head_revision=m.source_head_revision
                      ORDER BY c.item_id COLLATE "C" LIMIT 5000"""),
                        {"tenant": customer["tenant"], "source": customer["source"]},
                    ).mappings()
                )
            assert len(rows) == 5000
            for grouping in (None, {"mode": "none"}):
                expected = [
                    document.catalog_index_fields(
                        r["catalog"],
                        customer["tenant"],
                        r["item_id"],
                        r["source_id"],
                        "catalog-index-v2",
                        grouping,
                    )
                    for r in rows
                ]
                timings = {"before": [], "candidate": []}
                for repeat in range(args.repeats):
                    modes = ("before", "candidate") if repeat % 2 == 0 else ("candidate", "before")
                    for mode in modes:
                        function = document.catalog_index_fields if mode == "before" else candidate
                        began = time.perf_counter()
                        actual = [
                            function(
                                r["catalog"],
                                customer["tenant"],
                                r["item_id"],
                                r["source_id"],
                                "catalog-index-v2",
                                grouping,
                            )
                            for r in rows
                        ]
                        timings[mode].append((time.perf_counter() - began) * 1000)
                        assert _same_json(actual, expected)
                report["reports"].append(
                    {
                        "tenant": customer["tenant"],
                        "rows": len(rows),
                        "grouping": grouping,
                        "typed_field_equivalence": True,
                        "timings_ms": timings,
                        "median_ms": {k: statistics.median(v) for k, v in timings.items()},
                    }
                )
                save(output, report)
        # Explicit missing/null/existing key behavior, both schemas and grouping
        # cases protect the default semantics beyond this ungrouped catalog.
        for body in (
            None,
            {},
            {"group_key": None},
            {"group_key": "existing"},
            {
                "group_id": "g",
                "dependencies": [
                    {"type": "group", "id": "g", "incarnation": "inc", "lifecycle": "active"}
                ],
            },
        ):
            for schema in ("catalog-index-v1", "catalog-index-v2"):
                for recipe in (None, {"mode": "none"}, {"mode": "group", "attribute_keys": []}):
                    assert _same_json(
                        document.catalog_index_fields(body, "tenant", "item", None, schema, recipe),
                        candidate(body, "tenant", "item", None, schema, recipe),
                    )
        report["completed"] = True
        save(output, report)
        print(
            {
                "completed": True,
                "medians": [
                    {k: r[k] for k in ("tenant", "grouping", "median_ms")}
                    for r in report["reports"]
                ],
            }
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
