"""Read-only diagnosis of declared synthetic products' catalog associations."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--item", required=True, action="append")
    args = parser.parse_args()
    state = json.loads(args.state.read_text())
    customers = state["customers"]
    items = sorted(set(args.item))
    if (
        len(customers) != 3
        or len({c["tenant"] for c in customers}) != 3
        or not 1 <= len(items) <= 20
    ):
        raise ValueError("Expected three owned tenants and at most20 declared product identities")
    for customer in customers:
        if (
            not customer["tenant"].startswith("pilot-" + state["run_id"] + "-")
            or not set(items) <= customer["expected"].keys()
        ):
            raise ValueError("Declared product or tenant is outside the frozen fixture")
    if args.output.exists():
        raise ValueError("Preserve earlier diagnostic evidence")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "state_sha256": hashlib.sha256(args.state.read_bytes()).hexdigest(),
        "helper_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "scope": "Read-only repeatable-read point diagnosis; no renewal or benchmark qualification",
        "canonical_mutations_applied": 0,
        "qualified": False,
        "complete": False,
        "customers": [],
    }
    engine = create_engine(os.environ["TEST_ADMIN_URL"], pool_size=1, max_overflow=0)
    try:
        for customer in customers:
            tenant, source = customer["tenant"], customer["source"]
            result = {"tenant": tenant, "items": []}
            with (
                engine.connect().execution_options(isolation_level="REPEATABLE READ") as c,
                c.begin(),
            ):
                c.execute(text("SET TRANSACTION READ ONLY"))
                c.execute(text("SET LOCAL statement_timeout='5s'"))
                result["active_product_count"] = c.execute(
                    text("""SELECT count(*) FROM platform.canonical_item
                  WHERE tenant_id=:t AND source_id=:s AND lifecycle='active'
                    AND placement_bucket=(SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:t)"""),
                    {"t": tenant, "s": source},
                ).scalar_one()
                if result["active_product_count"] != len(customer["expected"]):
                    raise ValueError("Current product cardinality differs from the frozen fixture")
                for item in items:
                    params = {"t": tenant, "s": source, "item": item, "offer": "offer-" + item}
                    product = (
                        c.execute(
                            text("""SELECT item_id,incarnation,head_revision,lifecycle
                      FROM platform.canonical_item WHERE tenant_id=:t AND source_id=:s AND item_id=:item
                        AND placement_bucket=(SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:t)"""),
                            params,
                        )
                        .mappings()
                        .one()
                    )
                    offers = list(
                        c.execute(
                            text("""SELECT i.entity_id,i.incarnation,i.head_revision,i.lifecycle,
                        o.item_id_lookup,o.item_incarnation_lookup,o.inventory
                      FROM platform.catalog_identity i JOIN platform.catalog_offer o
                        USING(tenant_id,source_id,entity_type,entity_id)
                      WHERE i.tenant_id=:t AND i.source_id=:s AND i.entity_type='offer'
                        AND (o.item_id_lookup=:item OR i.entity_id=:offer)
                      ORDER BY i.entity_id LIMIT 101"""),
                            params,
                        ).mappings()
                    )
                    if len(offers) > 100:
                        raise ValueError("Offer association diagnostic exceeds its bound")
                    inventory_ids = {"inv-" + item} | {
                        o["inventory"]["id"] for o in offers if o["inventory"] is not None
                    }
                    inventories = list(
                        c.execute(
                            text("""SELECT i.entity_id,i.incarnation,i.head_revision,i.lifecycle,
                        b.verified_until FROM platform.catalog_identity i JOIN platform.catalog_inventory b
                        USING(tenant_id,source_id,entity_type,entity_id)
                      WHERE i.tenant_id=:t AND i.source_id=:s AND i.entity_type='inventory'
                        AND i.entity_id=ANY(CAST(:identifiers AS text[])) ORDER BY i.entity_id"""),
                            {"t": tenant, "s": source, "identifiers": sorted(inventory_ids)},
                        ).mappings()
                    )
                    current = [
                        o
                        for o in offers
                        if o["lifecycle"] == "active"
                        and o["item_id_lookup"] == item
                        and o["item_incarnation_lookup"] == str(product["incarnation"])
                    ]
                    result["items"].append(
                        {
                            "product": dict(product),
                            "offers": [dict(o) for o in offers],
                            "inventories": [dict(i) for i in inventories],
                            "current_offer_count": len(current),
                        }
                    )
            report["customers"].append(result)
        report["complete"] = True
    finally:
        engine.dispose()
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        args.output.write_text(json.dumps(report, indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
