"""Resumable stage extension through public bulk, catalog and publication APIs."""

import argparse
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import httpx
from common import API, ROOT, load_state, save, transcript
from journey import item_body
from scalability_catalogs import generate_scaled


def preparation_request(api, method, path, body=None, statuses=(200, 201, 202)):
    # Every preparation mutation carries a durable operation/event/publication
    # identity. A lost response must replay exactly that identity and body.
    # Search qualification records every failure and never uses this helper.
    began = time.monotonic()
    while True:
        try:
            value = api.request(method, path, body, statuses=(*statuses, 429, 503))
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            transcript(
                {
                    "tenant": api.customer["tenant"],
                    "method": method,
                    "path": path,
                    "preparation_transport_error": type(exc).__name__,
                    "elapsed_seconds": time.monotonic() - began,
                }
            )
            if time.monotonic() - began > 300:
                raise
            time.sleep(1)
            continue
        error = value.get("error", {})
        if not error or (404 in statuses and error.get("code") == "RESOURCE_NOT_FOUND"):
            return value
        assert error.get("retryable"), value
        if time.monotonic() - began > 300:
            raise TimeoutError(value)
        time.sleep(max(1, error.get("retry_after_ms", 1000) / 1000))


def bulk(api, identifier, records):
    path = "/v1/canonical/bulk-operations/" + identifier
    initial = preparation_request(api, "GET", path, statuses=(200, 404))
    if "state" not in initial:
        initial = preparation_request(
            api,
            "POST",
            "/v1/canonical/bulk-operations",
            {
                "operation_id": identifier,
                "expected_chunks": math.ceil(len(records) / 100),
                "expected_records": len(records),
            },
        )
    assert initial["expected_records"] == len(records)
    if initial["state"] == "receiving":
        for ordinal, offset in enumerate(range(0, len(records), 100)):
            preparation_request(
                api,
                "PUT",
                path + f"/records/{ordinal}",
                {"records": records[offset : offset + 100]},
            )
        preparation_request(api, "POST", path + "/actions/validate", None)
        initial = preparation_request(api, "GET", path)
    if initial["state"] == "validated":
        preparation_request(api, "POST", path + "/actions/commit", None)
    began = time.monotonic()
    while True:
        status = preparation_request(api, "GET", path)
        if status["state"] == "completed":
            break
        assert status["state"] in ("pending", "processing", "retry_wait"), status
        if time.monotonic() - began > 21600:
            raise TimeoutError(status)
        time.sleep(3)
    assert status["accepted"] == len(records) and status["rejected"] == 0, status
    outcomes = []
    after = -1
    while True:
        page = preparation_request(api, "GET", path + f"/outcomes?after={after}&limit=100")
        outcomes.extend(row["outcome"]["result"] for row in page["outcomes"])
        if page["next_after"] is None:
            break
        after = page["next_after"]
    assert len(outcomes) == len(records)
    return outcomes, status


def catalog(customer, kind, identifier, payload=None, previous=None):
    value = {
        "event_id": ("create-" if previous is None else "publish-") + kind + "-" + identifier,
        "source_id": customer["source"],
        "entity_type": kind,
        "entity_id": identifier,
        "operation": "create" if previous is None else "set_visibility",
        "expected_head_revision": 0 if previous is None else previous["head_revision"],
        "authority_generation": 1,
        "scope_epoch": 1,
    }
    if previous is None:
        value["payload"] = {"type": kind, **payload}
    else:
        value.update(incarnation=previous["incarnation"], active=True)
    return value


def extend(customer, index, previous_count, count):
    api = API(customer)
    began = time.perf_counter()
    products = generate_scaled(index, count)[previous_count:]
    prefix = f"scale-{count}"
    completed = [
        preparation_request(
            api, "GET", f"/v1/canonical/bulk-operations/{prefix}-{phase}", statuses=(200, 404)
        )
        for phase in ("creates", "offers", "visibility")
    ]
    if all(status.get("state") == "completed" for status in completed):
        for status, expected in zip(
            completed, (2 * len(products), 2 * len(products), len(products)), strict=True
        ):
            assert (
                status["expected_records"] == status["accepted"] == expected
                and status["rejected"] == 0
            ), status
        return finish(api, customer, previous_count, count, products, completed, began)
    brands = {
        f"brand-{i}": preparation_request(api, "GET", f"/v1/catalog/brand/brand-{i}")
        for i in range(5)
    }
    categories = {
        f"category-{i}": preparation_request(api, "GET", f"/v1/catalog/category/category-{i}")
        for i in range(5)
    }

    def ref(value):
        return {"id": value["entity_id"], "incarnation": value["incarnation"]}

    until = (datetime.fromisoformat(customer["observed_at"]) + timedelta(days=7)).isoformat()
    creates = []
    for product in products:
        product["payload"] = {
            "title": product["title"],
            "catalog": {
                "description": product["description"],
                "brand": ref(brands[product["brand"]]),
                "categories": [ref(categories[product["category"]])],
                "identifiers": [product["item_id"], product["model_identifier"]],
                "attributes": [{"key": "color", "kind": "text", "text": product["color"]}],
            },
        }
        creates.append(item_body(customer, product))
        creates.append(
            catalog(
                customer,
                "inventory",
                "inv-" + product["item_id"],
                {
                    "seller_id": "seller",
                    "stock_state": product["stock_state"],
                    "quantity": "0" if product["stock_state"] == "out_of_stock" else "5",
                    "unit": "each",
                    "verified_until": until,
                },
            )
        )
    results, created_status = bulk(api, prefix + "-creates", creates)
    creates.clear()
    item_refs = {r["entity"]["id"]: r["entity"] for r in results if "entity" in r}
    inventories = {r["entity_id"]: r for r in results if r.get("entity_type") == "inventory"}
    del results
    offers = []
    for product in products:
        identifier = product["item_id"]
        inventory = inventories["inv-" + identifier]
        offers.append(catalog(customer, "inventory", inventory["entity_id"], previous=inventory))
        offers.append(
            catalog(
                customer,
                "offer",
                "offer-" + identifier,
                {
                    "item": {"id": identifier, "incarnation": item_refs[identifier]["incarnation"]},
                    "inventory": ref(inventory),
                    "seller_id": "seller",
                    "market": "IR",
                    "price_amount": product["price_amount"],
                    "currency": "IRR",
                    "amount_scale": 0,
                    "valid_until": until,
                    "commercial_verified_until": until,
                },
            )
        )
    results, offer_status = bulk(api, prefix + "-offers", offers)
    offers.clear()
    item_refs.clear()
    inventories.clear()
    visible = [
        catalog(customer, "offer", r["entity_id"], previous=r)
        for r in results
        if r.get("entity_type") == "offer"
    ]
    _, visible_status = bulk(api, prefix + "-visibility", visible)
    return finish(
        api,
        customer,
        previous_count,
        count,
        products,
        [created_status, offer_status, visible_status],
        began,
    )


def finish(api, customer, previous_count, count, products, statuses, began):
    prefix = f"scale-{count}"
    for ordinal, offset in enumerate(range(0, len(products), 1000)):
        preparation_request(
            api,
            "POST",
            "/v1/publications",
            {
                "schema_version": "1.0",
                "publication_id": f"{prefix}-publication-{ordinal}",
                "authority_generation": 1,
                "scope_epoch": 1,
                "scope": {
                    "scope_id": "items",
                    "item_ids": [p["item_id"] for p in products[offset : offset + 1000]],
                },
            },
        )
    for product in products:
        customer["expected"][product["item_id"]] = product["title"]
    result = {
        "tenant": customer["tenant"],
        "previous_count": previous_count,
        "count": count,
        "submitted_products": len(products),
        "preparation_invocation_seconds": time.perf_counter() - began,
        "bulk": statuses,
    }
    save(f"{customer['slug']}-s{count}-ingestion.json", result)
    api.client.close()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, choices=[5000, 50000], required=True)
    args = parser.parse_args()
    assert ROOT.name == "remediation", "Preserve historical pilot state"
    state = load_state()
    previous = state.get("catalog_stage_count", 500)
    assert previous in (500, 5000) and args.count > previous
    # Bulk ingestion is a preparation workload, distinct from the frozen load
    # generator. Avoid retaining three 50K phase graphs in one process.
    if args.count == 50000:
        results = [extend(c, i, previous, args.count) for i, c in enumerate(state["customers"])]
    else:
        with ThreadPoolExecutor(3) as pool:
            futures = [
                pool.submit(extend, c, i, previous, args.count)
                for i, c in enumerate(state["customers"])
            ]
            results = [f.result() for f in futures]
    assert all(len(c["expected"]) == args.count for c in state["customers"])
    state["catalog_stage_count"] = args.count
    state.setdefault("scalability_ingestion", {})[str(args.count)] = results
    save("state.json", state)
    save(f"s{args.count}-ingestion.json", results)
    print(results, flush=True)


if __name__ == "__main__":
    main()
