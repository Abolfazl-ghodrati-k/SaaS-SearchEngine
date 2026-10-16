"""HTTP probes for host-controlled faults in the owned disposable stack."""

import argparse
import hashlib
import json
import time

from common import API, ROOT, admin_engine, load_state, ranks, save
from journey import item_body
from sqlalchemy import text


def inventory():
    engine = admin_engine()
    result = {}
    with engine.connect() as connection:
        for table in (
            "canonical_item",
            "catalog_identity",
            "catalog_brand",
            "catalog_model",
            "catalog_taxonomy",
            "catalog_category",
            "catalog_group",
            "catalog_offer",
            "catalog_inventory",
            "catalog_edge",
            "source_registration",
            "lexical_registry_revision",
            "search_generation",
        ):
            present = connection.execute(
                text("SELECT to_regclass(:name)"), {"name": "platform." + table}
            ).scalar_one()
            if present is None:
                result[table] = "unavailable: table absent"
                continue
            rows = [
                dict(row)
                for row in connection.execute(text(f"SELECT * FROM platform.{table}")).mappings()
            ]
            normalized = sorted(json.dumps(row, sort_keys=True, default=str) for row in rows)
            result[table] = {
                "count": len(rows),
                "sha256": hashlib.sha256("\n".join(normalized).encode()).hexdigest(),
            }
    engine.dispose()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=("inventory", "engine-down", "database-down", "verify", "prepare", "converge"),
    )
    args = parser.parse_args()
    state = load_state()
    customer = state["customers"][0]
    api = API(customer)
    result = {"action": args.action}
    if args.action == "inventory":
        # Take the fault baseline only after the final mixed-load mutation is
        # visible; ordinary asynchronous convergence is not fault corruption.
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            value = api.search({"q": "افزوده"})
            if value["items"] == [{"item_id": "PRD-NEW", "title": customer["expected"]["PRD-NEW"]}]:
                break
            time.sleep(1)
        assert value["items"] == [{"item_id": "PRD-NEW", "title": customer["expected"]["PRD-NEW"]}]
        result["inventory"] = inventory()
    elif args.action in ("engine-down", "database-down"):
        started = time.perf_counter()
        path = "/v1/search" if args.action == "engine-down" else "/v1/canonical/owned-item-scope"
        result["response"] = api.request(
            "POST" if args.action == "engine-down" else "GET",
            path,
            {"q": "Sentinel"} if args.action == "engine-down" else None,
            statuses=(503,),
        )
        result["seconds"] = time.perf_counter() - started
    elif args.action == "verify":
        for c in state["customers"]:
            value = API(c).search({"q": "Sentinel", "facets": ["source"]})
            assert ranks(value) == ["PRD-0006"]
            canonical = API(c).get("/v1/canonical/entities/item/PRD-0001")
            assert canonical["tenant_id"] == c["tenant"]
        result["inventory"] = inventory()
        original = json.loads((ROOT / "recovery-inventory.json").read_text())["inventory"]
        assert result["inventory"] == original, (original, result["inventory"])
    elif args.action == "prepare":
        receipts = []
        for i in range(20):
            identity = f"RECOVERY-{i:02d}"
            product = {"item_id": identity, "payload": {"title": "بازیابی " + str(i)}}
            accepted = api.post("/v1/canonical/mutations", item_body(customer, product))
            receipts.append(accepted["receipt_id"])
            customer["expected"][identity] = product["payload"]["title"]
        api.post(
            "/v1/publications",
            {
                "schema_version": "1.0",
                "publication_id": "publish-recovery",
                "authority_generation": 1,
                "scope_epoch": 1,
                "scope": {
                    "scope_id": "items",
                    "item_ids": [f"RECOVERY-{i:02d}" for i in range(20)],
                },
            },
        )
        save("state.json", state)
        result["receipts"] = receipts
    elif args.action == "converge":
        started = time.perf_counter()
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            value = api.search({"q": "بازیابی", "size": 100})
            if len(value["items"]) == 20:
                break
            time.sleep(0.5)
        assert len(value["items"]) == 20, value
        assert set(ranks(value)) == {f"RECOVERY-{i:02d}" for i in range(20)}
        result.update(seconds=time.perf_counter() - started, search=value)
    save("recovery-" + args.action + ".json", result)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
