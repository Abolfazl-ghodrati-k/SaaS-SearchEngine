"""Public exact broad/query pagination against a separate canonical oracle."""

import argparse
import time
from collections import Counter

import httpx
from common import API, ROOT, admin_engine, load_state, save
from sqlalchemy import text

ALL_QUERY = "کالای نمونه آزمونرتبه افزوده A55"


def canonical_oracle(customer):
    engine = admin_engine()
    try:
        with engine.connect() as c:
            return [
                dict(r)
                for r in c.execute(
                    text("""SELECT c.item_id,c.metadata->>'title' AS title,
              coalesce(m.document#>'{catalog,category_ids}','[]'::jsonb) AS categories,
              (SELECT max((o->>'price_amount')::bigint) FROM jsonb_array_elements(
                coalesce(m.document#>'{catalog,offers}','[]'::jsonb)) o WHERE
                (o->>'eligible')::boolean AND o->>'currency'='IRR' AND (o->>'amount_scale')::integer=0
                AND (o->>'valid_until')::timestamptz>clock_timestamp()
                AND (o->>'commercial_verified_until')::timestamptz>clock_timestamp()
                AND (o->>'commercial_valid_from' IS NULL OR (o->>'commercial_valid_from')::timestamptz<=clock_timestamp())) AS price
              FROM platform.canonical_item c JOIN platform.item_materialization m USING(placement_bucket,tenant_id,item_id)
              WHERE c.tenant_id=:tenant AND c.source_id=:source AND c.lifecycle='active'
                AND c.incarnation=m.incarnation AND c.head_revision=m.source_head_revision ORDER BY c.item_id COLLATE "C"
              """),
                    {"tenant": customer["tenant"], "source": customer["source"]},
                ).mappings()
            ]
    finally:
        engine.dispose()


def cohorts(rows, targets=(1000, 5000, 10000, 50000)):
    yield "all", {}, rows
    for target in targets:
        if target > len(rows):
            continue
        if target == len(rows):
            # The all-results cohort already exercises this exact cardinality.
            continue
        found = None
        categories = sorted({v for r in rows for v in r["categories"]})
        for category in categories:
            subset = [r for r in rows if category in r["categories"]]
            filters = [{"field": "category", "operator": "equals", "value": category}]
            if len(subset) == target:
                found = ({"filters": filters}, subset)
                break
            eligible = sorted(
                (r for r in subset if r["price"] is not None),
                key=lambda r: r["price"],
                reverse=True,
            )
            if len(eligible) < target:
                continue
            cutoff = eligible[target - 1]["price"]
            expected = [r for r in eligible if r["price"] >= cutoff]
            if len(expected) == target:
                found = (
                    {
                        "currency": "IRR",
                        "amount_scale": 0,
                        "filters": filters
                        + [{"field": "price", "operator": "range", "value": {"gte": cutoff}}],
                    },
                    expected,
                )
                break
        if found:
            yield f"matches-{target}", *found
        else:
            yield f"matches-{target}-unsupported-exact-fixture", None, []


def traverse(customer, request, expected):
    api = API(customer)
    expected_ids = sorted(r["item_id"] for r in expected)
    expected_titles = {r["item_id"]: r["title"] for r in expected}
    source_facet = [{"value": customer["source"], "count": len(expected)}] if expected else []
    counts = Counter(v for r in expected for v in set(r["categories"]))
    category_facet = [
        {"value": v, "count": n}
        for v, n in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    ]
    records, seen = [], []
    cleanup = {"required": False}
    cursor = release_token = generation = None
    began = time.perf_counter()
    failure = None
    try:
        while True:
            started = time.perf_counter()
            try:
                value = api.request(
                    "POST",
                    "/v1/search",
                    {**request, **({"cursor": cursor} if cursor else {})},
                    statuses=(200, 400, 409, 410, 429, 503),
                )
            except httpx.TransportError as exc:
                failure = {"transport_error": type(exc).__name__}
                records.append(
                    {
                        "page": len(records) + 1,
                        "latency_ms": (time.perf_counter() - started) * 1000,
                        "failure": failure,
                    }
                )
                break
            except AssertionError as exc:
                failure = {"violation": str(exc)[:2000]}
                records.append(
                    {
                        "page": len(records) + 1,
                        "latency_ms": (time.perf_counter() - started) * 1000,
                        "failure": failure,
                    }
                )
                break
            elapsed = (time.perf_counter() - started) * 1000
            records.append({"page": len(records) + 1, "latency_ms": elapsed, "response": value})
            if "error" in value:
                failure = value["error"]
                break
            release_token = release_token or value.get("next_cursor")
            try:
                assert (
                    value["item_total"] == len(expected_ids) and value["total_relation"] == "exact"
                ), value
                assert value["facets"]["source"] == source_facet, value
                assert value["facets"]["category"] == category_facet, value
                assert all(m["complete"] for m in value["facet_metadata"].values()), value
                generation = generation or value["generation_id"]
                assert value["generation_id"] == generation, value
                for item in value["items"]:
                    assert item["title"] == expected_titles[item["item_id"]], item
                ids = [i["item_id"] for i in value["items"]]
                assert ids == expected_ids[len(seen) : len(seen) + len(ids)], value
                seen.extend(ids)
                cursor = value["next_cursor"]
                if not cursor:
                    assert seen == expected_ids
                    break
            except (AssertionError, KeyError, TypeError) as exc:
                failure = {"violation": type(exc).__name__, "detail": str(exc)[:2000]}
                break
        return {
            "expected": len(expected_ids),
            "returned": len(seen),
            "complete": seen == expected_ids and failure is None,
            "pages": len(records),
            "first_page_ms": records[0]["latency_ms"],
            "complete_traversal_seconds": time.perf_counter() - began,
            "failure": failure,
            "page_records": records,
            "release": cleanup,
        }
    finally:
        if release_token:
            cleanup["required"] = True
            release_began = time.perf_counter()
            try:
                released = api.request(
                    "POST",
                    "/v1/search/cursors/release",
                    {"cursor": release_token},
                    statuses=(204, 404, 503),
                )
                if "error" in released:
                    cleanup["error"] = released["error"]
            except httpx.TransportError as exc:
                # Preserve traversal evidence even if cleanup is unavailable.
                # The server's bounded expiry still applies to this reservation.
                cleanup["transport_error"] = type(exc).__name__
            except AssertionError as exc:
                cleanup["violation"] = str(exc)[:2000]
            finally:
                cleanup["latency_ms"] = (time.perf_counter() - release_began) * 1000
        api.client.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, choices=(500, 5000, 50000), required=True)
    parser.add_argument("--label", required=True)
    args = parser.parse_args()
    assert not (ROOT / f"s{args.count}-exact-{args.label}.json").exists()
    results = []
    for customer in load_state()["customers"]:
        rows = canonical_oracle(customer)
        assert len(rows) == args.count
        for name, extra, expected in cohorts(rows):
            if extra is None:
                result = {"tenant": customer["tenant"], "cohort": name, "supported": False}
            else:
                request = {
                    "q": ALL_QUERY,
                    "size": 50,
                    "facets": ["source", "category"],
                    "sort": {"field": "identifier", "direction": "asc"},
                    **extra,
                }
                result = {
                    "tenant": customer["tenant"],
                    "cohort": name,
                    "query": request,
                    **traverse(customer, request, expected),
                }
            results.append(result)
            save(f"s{args.count}-exact-{args.label}.json", results)
            print({k: v for k, v in result.items() if k != "page_records"}, flush=True)
    if any(
        r.get("supported") is not False
        and (
            not r["complete"]
            or "error" in r.get("release", {})
            or "transport_error" in r.get("release", {})
            or "violation" in r.get("release", {})
        )
        for r in results
    ):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
