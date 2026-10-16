"""Serial page-50 diagnostics with fixed literals and independent exact oracles."""

import argparse
import hashlib
import json
import math
import re
import time
from collections import Counter

import httpx
from common import API, ROOT, admin_engine, load_state, save
from scalability_queries import ALL_QUERY, canonical_oracle, cohorts
from sqlalchemy import text


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


def literal_membership(customer, query):
    engine = admin_engine()
    try:
        with engine.connect() as c:
            rows = c.execute(
                text("""SELECT item_id,metadata->>'title' AS title,
              metadata#>>'{catalog,description}' AS description FROM platform.canonical_item
              WHERE tenant_id=:tenant AND source_id=:source AND lifecycle='active'"""),
                {"tenant": customer["tenant"], "source": customer["source"]},
            ).mappings()
            # These controlled literal tokens are never present in fixture brand
            # names or item IDs. Keep the oracle independent of engine results.
            pattern = re.compile(r"\b" + re.escape(query.casefold()) + r"\b")
            return {
                r["item_id"]
                for r in rows
                if pattern.search(
                    ((r["title"] or "") + " " + (r["description"] or ""))
                    .casefold()
                    .replace("ي", "ی")
                    .replace("ك", "ک")
                )
            }
    finally:
        engine.dispose()


def stock_membership(customer):
    engine = admin_engine()
    try:
        with engine.connect() as c:
            return set(
                c.execute(
                    text("""WITH observed AS MATERIALIZED(SELECT clock_timestamp() AS at)
              SELECT c.item_id FROM platform.canonical_item c
              JOIN platform.item_materialization m USING(placement_bucket,tenant_id,item_id)
              CROSS JOIN observed n WHERE c.tenant_id=:tenant AND c.source_id=:source
                AND c.lifecycle='active' AND c.incarnation=m.incarnation AND c.head_revision=m.source_head_revision
                AND EXISTS(SELECT FROM jsonb_array_elements(coalesce(m.document#>'{catalog,offers}','[]'::jsonb)) o
                  WHERE (o->>'eligible')::boolean AND o->>'currency'='IRR' AND (o->>'amount_scale')::integer=0
                    AND (o->>'valid_until')::timestamptz>n.at AND (o->>'commercial_verified_until')::timestamptz>n.at
                    AND (o->>'commercial_valid_from' IS NULL OR (o->>'commercial_valid_from')::timestamptz<=n.at)
                    AND o->>'stock_state'='in_stock' AND (o->>'stock_verified_until')::timestamptz>n.at)"""),
                    {"tenant": customer["tenant"], "source": customer["source"]},
                ).scalars()
            )
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, choices=(500, 5000, 50000), required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--cohort")
    parser.add_argument("--ranking-reference")
    args = parser.parse_args()
    output = f"s{args.count}-selectivity-{args.label}.json"
    assert not (ROOT / output).exists()
    reports = []
    ranking_reference = None
    reference_sha256 = None
    if args.ranking_reference:
        assert args.ranking_reference == args.ranking_reference.split("/")[-1]
        reference_path = ROOT / args.ranking_reference
        ranking_reference = json.loads(reference_path.read_text())
        assert ranking_reference["catalog_count"] == args.count
        reference_sha256 = hashlib.sha256(reference_path.read_bytes()).hexdigest()
    search_sequence = 0
    for customer in load_state()["customers"]:
        rows = canonical_oracle(customer)
        assert len(rows) == args.count
        cases = []
        cases.append(
            (
                "exact-identifier",
                {
                    "q": "PRD-0100",
                    "filters": [{"field": "identifier", "operator": "equals", "value": "PRD-0100"}],
                },
                [r for r in rows if r["item_id"] == "PRD-0100"],
                None,
            )
        )
        for query in ("Sentinel", "M05", "کالای"):
            ids = literal_membership(customer, query)
            cases.append(
                (
                    "fixed-literal-" + query,
                    {"q": query},
                    [r for r in rows if r["item_id"] in ids],
                    None,
                )
            )
        for name, extra, expected in cohorts(rows, targets=(100, 1000)):
            if extra is not None:
                cases.append(
                    ("fixed-cardinality-" + name, {"q": ALL_QUERY, **extra}, expected, None)
                )
        stock_ids = stock_membership(customer)
        cases.append(
            (
                "structured-stock",
                {
                    "q": ALL_QUERY,
                    "currency": "IRR",
                    "amount_scale": 0,
                    "filters": [{"field": "stock", "operator": "equals", "value": "in_stock"}],
                    "facets": ["category", "source", "stock"],
                },
                [r for r in rows if r["item_id"] in stock_ids],
                None,
            )
        )
        generation = customer["generations"][str(customer.get("serving_version", 2))]
        ranking_result = generation["ranking"]
        if ranking_reference:
            reference = ranking_reference["tenants"][customer["tenant"]]
            assert reference["complete"] and reference["restored"] == reference["before"]
            ranking_result = reference["before"]["ranking"]
            assert ranking_result["generation_id"] == generation["construction"]["generation_id"]
            assert (
                ranking_result["compiled_semantic_digest"]
                == generation["ranking"]["compiled_semantic_digest"]
            )
        elif args.count != 500 and args.cohort in (None, "weighted-ranking"):
            raise AssertionError(
                "Expanded-catalog relevance needs a same-catalog historical reference"
            )
        ranking = ranking_result["items"]
        ranking_ids = [r["item_id"] for r in ranking]
        cases.append(
            (
                "weighted-ranking",
                {"q": "آزمونرتبه"},
                [r for r in rows if r["item_id"] in ranking_ids],
                ranking_ids,
            )
        )
        if args.cohort:
            cases = [case for case in cases if case[0] == args.cohort]
            assert len(cases) == 1, "Unknown diagnostic cohort"
        api = API(customer)
        observed_response = {}

        def observe_response(response):
            observed_response["status"] = response.status_code

        api.client.event_hooks["response"].append(observe_response)
        try:
            for name, query, expected, relevance in cases:
                expected_ids = relevance or sorted(r["item_id"] for r in expected)
                categories = Counter(v for r in expected for v in set(r["categories"]))
                category_facet = [
                    {"value": v, "count": n}
                    for v, n in sorted(categories.items(), key=lambda p: (-p[1], p[0]))
                ]
                request = {"size": 50, "facets": ["category", "source"], **query}
                if relevance is None:
                    request["sort"] = {"field": "identifier", "direction": "asc"}
                samples = []
                for repeat in range(args.repeats):
                    began = time.perf_counter()
                    cursor = None
                    sample = {"repeat": repeat, "search_sequence": search_sequence}
                    search_sequence += 1
                    observed_response.clear()
                    try:
                        value = api.request(
                            "POST", "/v1/search", request, statuses=(200, 400, 409, 410, 429, 503)
                        )
                        sample["http_ms"] = (time.perf_counter() - began) * 1000
                        sample.update(observed_response)
                        if "error" in value:
                            sample["error"] = value["error"]
                        else:
                            cursor = value["next_cursor"]
                            assert (
                                value["item_total"] == len(expected_ids)
                                and value["total_relation"] == "exact"
                            ), value
                            assert [i["item_id"] for i in value["items"]] == expected_ids[:50], (
                                value
                            )
                            api.assert_items(value)
                            assert value["facets"]["category"] == category_facet, value
                            if "stock" in request["facets"]:
                                assert value["facets"]["stock"] == (
                                    [{"value": "in_stock", "count": len(expected_ids)}]
                                    if expected_ids
                                    else []
                                ), value
                            assert value["facets"]["source"] == (
                                [{"value": customer["source"], "count": len(expected_ids)}]
                                if expected_ids
                                else []
                            ), value
                            assert all(m["complete"] for m in value["facet_metadata"].values()), (
                                value
                            )
                            assert (
                                value["generation_id"]
                                == customer["generations"][str(customer.get("serving_version", 2))][
                                    "construction"
                                ]["generation_id"]
                            )
                            sample["returned"] = len(value["items"])
                    except httpx.TransportError as exc:
                        sample["transport_error"] = type(exc).__name__
                    except AssertionError as exc:
                        sample["violation"] = str(exc)
                    finally:
                        sample.setdefault("http_ms", (time.perf_counter() - began) * 1000)
                        if cursor:
                            release_began = time.perf_counter()
                            try:
                                released = api.request(
                                    "POST",
                                    "/v1/search/cursors/release",
                                    {"cursor": cursor},
                                    statuses=(204, 404, 503),
                                )
                                if "error" in released:
                                    sample["release_error"] = released["error"]
                            except httpx.TransportError as exc:
                                sample["release_transport_error"] = type(exc).__name__
                            sample["release_ms"] = (time.perf_counter() - release_began) * 1000
                        sample["operation_ms"] = (time.perf_counter() - began) * 1000
                        samples.append(sample)
                report = {
                    "tenant": customer["tenant"],
                    "cohort": name,
                    "query": request,
                    "exact_matches": len(expected_ids),
                    "match_fraction": len(expected_ids) / args.count,
                    "successes": sum(
                        "returned" in s and not any("error" in k for k in s) for s in samples
                    ),
                    "samples": samples,
                    "scope": "serial page50 plus required release; not frozen concurrency/throughput qualification",
                }
                if name == "weighted-ranking":
                    report["ranking_reference"] = (
                        args.ranking_reference or "original-500-product-generation"
                    )
                    report["ranking_reference_sha256"] = reference_sha256
                    report["ranking_scope"] = (
                        "Historical same-catalog/generation relevance regression; canonical membership and facets independently verified"
                    )
                for phase in ("http", "operation", "release"):
                    values = [s[phase + "_ms"] for s in samples if phase + "_ms" in s]
                    report[phase] = {
                        f"p{int(f * 100)}_ms": percentile(values, f) for f in (0.5, 0.95, 0.99)
                    }
                reports.append(report)
                save(output, reports)
                print({k: v for k, v in report.items() if k != "samples"}, flush=True)
        finally:
            api.client.close()
    if any(r["successes"] != args.repeats for r in reports):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
