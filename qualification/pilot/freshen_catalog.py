"""Repair pilot offer freshness through public CAS and prove nonempty offer filtering."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from common import API, ROOT, load_state, ranks, save
from journey import item_body


def freshen(customer):
    api = API(customer)
    products = json.loads((ROOT / (customer["slug"] + "-catalog.json")).read_text())
    valid_until = (datetime.fromisoformat(customer["observed_at"]) + timedelta(days=7)).isoformat()
    progress = ROOT / ("freshness-progress-" + customer["slug"] + ".json")
    report = (
        json.loads(progress.read_text())
        if progress.exists()
        else {"tenant": customer["tenant"], "patched_offers": [], "restored_metadata": []}
    )
    started = time.perf_counter()
    try:
        for product in products:
            identity = product["item_id"]
            if identity not in customer["expected"]:
                continue
            if identity in ("PRD-0007", "PRD-0009", "PRD-0010"):
                current = api.get("/v1/canonical/entities/item/" + identity)
                if not current["domains"][0]["payload"].get("catalog"):
                    body = item_body(
                        customer,
                        {
                            "item_id": identity,
                            "payload": {"catalog": product["payload"]["catalog"]},
                        },
                        operation="patch",
                        state=current,
                        event="restore-fixture-catalog-" + identity,
                    )
                    body["field_mask"] = ["catalog"]
                    report["restored_metadata"].append(api.post("/v1/canonical/mutations", body))
            offer = api.get("/v1/catalog/offer/offer-" + identity)
            if offer["payload"]["commercial_verified_until"] is None:
                report["patched_offers"].append(
                    api.post(
                        "/v1/catalog/mutations",
                        {
                            "event_id": "commercial-freshness-" + identity,
                            "source_id": customer["source"],
                            "entity_type": "offer",
                            "entity_id": "offer-" + identity,
                            "operation": "patch",
                            "incarnation": offer["incarnation"],
                            "expected_head_revision": offer["head_revision"],
                            "authority_generation": 1,
                            "scope_epoch": 1,
                            "changes": {"commercial_verified_until": valid_until},
                            "field_mask": ["commercial_verified_until"],
                        },
                    )
                )
            if len(report["patched_offers"]) % 25 == 0:
                save("freshness-progress-" + customer["slug"] + ".json", report)
        report["submission_seconds"] = time.perf_counter() - started
        save("freshness-progress-" + customer["slug"] + ".json", report)
        expected = {
            p["item_id"]
            for p in products
            if p["item_id"] in customer["expected"]
            and p["stock_state"] == "in_stock"
            and p["price_amount"] >= 5000000
            and "کالای" in p["description"]
        }
        query = {
            "q": "کالای",
            "size": 100,
            "currency": "IRR",
            "amount_scale": 0,
            "filters": [
                {"field": "stock", "operator": "equals", "value": "in_stock"},
                {"field": "price", "operator": "range", "value": {"gte": 5000000}},
            ],
            "facets": ["source", "stock"],
        }
        deadline = time.monotonic() + 1200
        while time.monotonic() < deadline:
            result = api.search(query)
            if result["next_cursor"]:
                api.post(
                    "/v1/search/cursors/release", {"cursor": result["next_cursor"]}, statuses=(204,)
                )
            if result["item_total"] == len(expected):
                break
            time.sleep(3)
        assert result["item_total"] == len(expected) > 0, (len(expected), result)
        seen = []
        release = None
        while True:
            result = api.search(query)
            seen.extend(ranks(result))
            release = release or result["next_cursor"]
            if not result["next_cursor"]:
                break
            query["cursor"] = result["next_cursor"]
        if release:
            api.post("/v1/search/cursors/release", {"cursor": release}, statuses=(204,))
        assert set(seen) == expected and len(seen) == len(expected)
        report.update(
            filtered_total=len(seen), filtered_ids=seen, total_seconds=time.perf_counter() - started
        )
        save("freshness-" + customer["slug"] + ".json", report)
        return report
    finally:
        api.client.close()


def main():
    state = load_state()
    if state.get("offer_freshness_verified") and (ROOT / "offer-freshness.json").exists():
        print("Offer filtering already verified; retained evidence.", flush=True)
        return
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(freshen, state["customers"]))
    state["offer_freshness_verified"] = True
    save("state.json", state)
    save("offer-freshness.json", results)
    print(
        "Real stock/price filters and complete cursor membership verified for all tenants.",
        flush=True,
    )


if __name__ == "__main__":
    main()
