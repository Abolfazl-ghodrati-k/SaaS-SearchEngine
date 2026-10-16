"""Measure equivalent offer lookups under forced RLS; roll back diagnostic DDL."""

import argparse
import json
import time

from common import ROOT, admin_engine, load_state, save
from sqlalchemy import text

from search_platform.search.profile import _same_json

OLD = """SELECT i.*,to_jsonb(o) AS offer_body,
  to_jsonb(v) AS inventory_identity,to_jsonb(b) AS inventory_body
  FROM platform.catalog_identity i JOIN platform.catalog_offer o
    ON o.tenant_id=i.tenant_id AND o.entity_id=i.entity_id AND i.entity_type='offer'
  LEFT JOIN platform.catalog_identity v ON v.tenant_id=i.tenant_id
    AND v.source_id=i.source_id AND v.entity_type='inventory' AND v.entity_id=o.inventory->>'id'
  LEFT JOIN platform.catalog_inventory b ON b.tenant_id=v.tenant_id
    AND b.source_id=v.source_id AND b.entity_type=v.entity_type AND b.entity_id=v.entity_id
  WHERE i.tenant_id=:tenant AND i.source_id=:source AND o.item->>'id'=:item
    AND o.item->>'incarnation'=:inc ORDER BY i.entity_id COLLATE "C" LIMIT 65"""
NEW = (
    OLD.replace("o.item->>'id'", "o.item_id_lookup")
    .replace("o.item->>'incarnation'", "o.item_incarnation_lookup")
    .replace(
        "LEFT JOIN platform.catalog_identity v ON v.tenant_id=i.tenant_id\n"
        "    AND v.source_id=i.source_id AND v.entity_type='inventory' AND v.entity_id=o.inventory->>'id'",
        "LEFT JOIN LATERAL (SELECT v.* FROM platform.catalog_identity v\n"
        "    WHERE v.tenant_id=i.tenant_id AND v.source_id=i.source_id\n"
        "    AND v.entity_type='inventory' AND v.entity_id=o.inventory->>'id' LIMIT 1) v ON true",
    )
)


def clean(rows):
    result = [dict(row) for row in rows]
    for row in result:
        row["incarnation"] = str(row["incarnation"])
        for key, value in list(row.items()):
            if hasattr(value, "isoformat"):
                row[key] = value.isoformat()
        row["offer_body"].pop("item_id_lookup", None)
        row["offer_body"].pop("item_incarnation_lookup", None)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--existing", action="store_true")
    args = parser.parse_args()
    label = (
        "s50000-projection-full-lookup-existing-v28d"
        if args.existing
        else "s50000-projection-full-lookup-diagnostic"
    )
    assert not (ROOT / (label + ".json")).exists()
    engine = admin_engine()
    report = {
        "scope": "Alternating SQL diagnostic during preparation, transactional DDL rolled back; no HTTP acceptance claim",
        "samples": [],
    }
    with engine.connect() as c:
        transaction = c.begin()
        try:
            c.execute(text("SET LOCAL lock_timeout='20s'"))
            c.execute(text("SET LOCAL statement_timeout='30s'"))
            if not args.existing:
                c.execute(
                    text(
                        "ALTER TABLE platform.catalog_offer ADD COLUMN item_id_lookup text GENERATED ALWAYS AS (item->>'id') STORED, ADD COLUMN item_incarnation_lookup text GENERATED ALWAYS AS (item->>'incarnation') STORED"
                    )
                )
                c.execute(
                    text(
                        'CREATE INDEX catalog_offer_canonical_item ON platform.catalog_offer (tenant_id,item_id_lookup,item_incarnation_lookup,entity_id COLLATE "C")'
                    )
                )
            c.execute(text("SET LOCAL ROLE search_worker"))
            assert c.execute(text("SELECT current_user")).scalar_one() == "search_worker"
            for customer in load_state()["customers"]:
                tenant = customer["tenant"]
                c.execute(
                    text("SELECT set_config('app.tenant_id',:tenant,true)"), {"tenant": tenant}
                )
                for identifier in ("PRD-0100", "PRD-1000"):
                    item = (
                        c.execute(
                            text(
                                "SELECT source_id,incarnation FROM platform.canonical_item WHERE tenant_id=:tenant AND item_id=:item"
                            ),
                            {"tenant": tenant, "item": identifier},
                        )
                        .mappings()
                        .one()
                    )
                    params = {
                        "tenant": tenant,
                        "source": item["source_id"],
                        "item": identifier,
                        "inc": str(item["incarnation"]),
                    }
                    for repeat in range(3):
                        results = {}
                        for name in (
                            ("before", "candidate") if repeat % 2 == 0 else ("candidate", "before")
                        ):
                            sql = OLD if name == "before" else NEW
                            began = time.perf_counter()
                            rows = clean(c.execute(text(sql), params).mappings().all())
                            wall = (time.perf_counter() - began) * 1000
                            plan = c.execute(
                                text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + sql), params
                            ).scalar_one()
                            report["samples"].append(
                                {
                                    "tenant": tenant,
                                    "item": identifier,
                                    "repeat": repeat,
                                    "kind": name,
                                    "wall_ms": wall,
                                    "rows": len(rows),
                                    "plan": plan,
                                }
                            )
                            results[name] = rows
                        assert _same_json(results["before"], results["candidate"]), params
        finally:
            transaction.rollback()
        report["rolled_back_column_absence"] = (
            c.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns WHERE table_schema='platform' AND table_name='catalog_offer' AND column_name IN ('item_id_lookup','item_incarnation_lookup')"
                )
            ).scalar_one()
            == 0
        )
        report["rolled_back_index_absence"] = (
            c.execute(
                text(
                    "SELECT count(*) FROM pg_indexes WHERE schemaname='platform' AND indexname='catalog_offer_canonical_item'"
                )
            ).scalar_one()
            == 0
        )
    assert report["rolled_back_column_absence"] == (not args.existing)
    assert report["rolled_back_index_absence"] == (not args.existing)
    if args.existing:
        report["scope"] = (
            "Read-only alternating SQL comparison under forced RLS with qualified persistent schema0069; contended preparation diagnostic, not HTTP qualification"
        )
    save(label + ".json", report)
    print(
        json.dumps(
            {"samples": len(report["samples"]), "exact_comparisons": 18, "rolled_back": True}
        )
    )
    engine.dispose()


if __name__ == "__main__":
    main()
