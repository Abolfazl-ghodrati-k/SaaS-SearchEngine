"""Diagnostic public cursor traversal identifying incomplete offer propagation."""

import json

from common import API, ROOT, load_state, ranks, save

reports = []
for c in load_state()["customers"]:
    products = json.loads((ROOT / (c["slug"] + "-catalog.json")).read_text())
    expected = {
        p["item_id"]
        for p in products
        if p["item_id"] in c["expected"]
        and p["stock_state"] == "in_stock"
        and p["price_amount"] >= 5000000
        and "کالای" in p["description"]
    }
    api = API(c)
    q = {
        "q": "کالای",
        "size": 100,
        "currency": "IRR",
        "amount_scale": 0,
        "filters": [
            {"field": "stock", "operator": "equals", "value": "in_stock"},
            {"field": "price", "operator": "range", "value": {"gte": 5000000}},
        ],
    }
    seen = []
    cursor = None
    while True:
        r = api.search(q)
        seen.extend(ranks(r))
        cursor = cursor or r["next_cursor"]
        if not r["next_cursor"]:
            break
        q["cursor"] = r["next_cursor"]
    if cursor:
        api.post("/v1/search/cursors/release", {"cursor": cursor}, statuses=(204,))
    missing = sorted(expected - set(seen))
    reports.append(
        {"tenant": c["tenant"], "expected": len(expected), "actual": len(seen), "missing": missing}
    )
    print(reports[-1], flush=True)
    api.client.close()
save("filter-propagation-diagnostic.json", reports)
