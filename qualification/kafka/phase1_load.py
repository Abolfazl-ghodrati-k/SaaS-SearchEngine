"""Phase 1 diagnostic copy of paired_load; historical harness remains unchanged.

The five timed cohorts, one-second think time, public release cost, stable-snapshot
oracles and frozen per-tenant/per-cohort latency/success gates are unchanged.
Additional dataset/user sizes extend coverage; they do not replace the old cases.
"""

import argparse
import hashlib
import sys
from pathlib import Path

# Reuse the historical catalog/oracle and evidence conventions without editing
# their measurements or changing the old harness's accepted API cursor version.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pilot"))
import json
import math
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx
from common import ROOT, load_state, save, token
from scalability_queries import ALL_QUERY, canonical_oracle


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--count", type=int, choices=(500, 5000, 50000), required=True)
    parser.add_argument("--users", type=int, choices=(1, 5, 10, 15, 30, 50), required=True)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--serving-path", choices=("verified", "indexed"), required=True)
    args = parser.parse_args()
    assert args.seconds > 0 and args.label.replace("-", "").isalnum()
    path = "kafka-paired-load-" + args.label + ".json"
    assert not (ROOT / path).exists()
    targets = json.loads((ROOT / "targets.json").read_text())
    assert targets["search_p95_ms_strictly_below"] == 400
    assert targets["search_p99_ms_strictly_below"] == 800
    assert targets["expected_success_fraction"] == 0.99
    state = load_state()
    customers = state["customers"]
    assert state["catalog_stage_count"] == args.count
    oracles = [canonical_oracle(c) for c in customers]
    assert all(len(rows) == args.count for rows in oracles), (
        "Catalog not canonically/materially complete"
    )
    cases = []
    for c, rows in zip(customers, oracles, strict=True):
        ordered = sorted(rows, key=lambda r: r["item_id"])
        category = sorted({v for r in rows for v in r["categories"]})[0]
        moderate = [r for r in ordered if category in r["categories"]]
        identifier = [r for r in ordered if r["item_id"] == "PRD-0100"]
        common = {"size": 20, "sort": {"field": "identifier", "direction": "asc"}}
        cases.append(
            [
                (
                    "identifier",
                    {
                        "q": "PRD-0100",
                        **common,
                        "filters": [
                            {"field": "identifier", "operator": "equals", "value": "PRD-0100"}
                        ],
                    },
                    identifier,
                    1,
                ),
                (
                    "moderate",
                    {
                        "q": ALL_QUERY,
                        **common,
                        "filters": [{"field": "category", "operator": "equals", "value": category}],
                    },
                    moderate,
                    1,
                ),
                ("broad", {"q": ALL_QUERY, **common}, ordered, 1),
                (
                    "facets",
                    {"q": ALL_QUERY, **common, "facets": ["source", "category"]},
                    ordered,
                    1,
                ),
                (
                    "pagination",
                    {"q": ALL_QUERY, **common, "facets": ["source", "category"]},
                    ordered,
                    2,
                ),
            ]
        )
    for customer_cases in cases:
        for name, body, expected, pages in customer_cases:
            # Canonical aggregate oracles are prepared before the timed window.
            counts = Counter(v for row in expected for v in set(row["categories"]))
            body["_expected_categories"] = [
                {"value": v, "count": n}
                for v, n in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
            ]
    bearers = [{"Authorization": "Bearer " + token(c)} for c in customers]
    lock = threading.Lock()
    samples = []
    begin = time.perf_counter()
    end = begin + args.seconds
    import os

    url = os.environ["PILOT_BASE_URL"]

    def user(number):
        sequence = number
        scheduled = begin
        turn = 0
        with httpx.Client(base_url=url, timeout=15, trust_env=False) as client:
            while time.perf_counter() < end:
                customer_index = (number + turn) % 3
                customer = customers[customer_index]
                bearer = bearers[customer_index]
                name, body, expected, pages = cases[customer_index][sequence % 5]
                expected_categories = body["_expected_categories"]
                body = {k: v for k, v in body.items() if k != "_expected_categories"}
                started = time.perf_counter()
                sample = {
                    "scheduled_monotonic": scheduled,
                    "started_monotonic": started,
                    "utc": datetime.now(timezone.utc).isoformat(),
                    "scheduling_lateness_ms": max(0, (started - scheduled) * 1000),
                    "tenant": customer["tenant"],
                    "user": number,
                    "sequence": sequence,
                    "case": name,
                    "expected_matches": len(expected),
                    "http": [],
                    "status": "unavailable",
                }
                cursor = release_cursor = None
                try:
                    for page in range(pages):
                        http_start = time.perf_counter()
                        try:
                            response = client.post(
                                "/v1/search",
                                json={**body, **({"cursor": cursor} if cursor else {})},
                                headers=bearer,
                            )
                        except httpx.TransportError as exc:
                            sample["http"].append(
                                {
                                    "kind": "search",
                                    "page": page,
                                    "start_offset_ms": (http_start - started) * 1000,
                                    "ms": (time.perf_counter() - http_start) * 1000,
                                    "status": "unavailable",
                                    "error": type(exc).__name__,
                                    "request_id": None,
                                }
                            )
                            raise
                        sample["http"].append(
                            {
                                "kind": "search",
                                "page": page,
                                "start_offset_ms": (http_start - started) * 1000,
                                "ms": (time.perf_counter() - http_start) * 1000,
                                "status": response.status_code,
                                "request_id": response.headers.get("x-request-id"),
                            }
                        )
                        sample["status"] = response.status_code
                        if response.status_code != 200:
                            sample["error"] = response.json().get("error", {}).get("code")
                            break
                        result = response.json()
                        cursor = result["next_cursor"]
                        release_cursor = release_cursor or cursor
                        assert cursor is None or cursor.startswith(
                            "v3." if args.serving_path == "indexed" else "v2."
                        ), "Incorrect API path"
                        assert result["total_scope"] == (
                            "indexed_pit_matches"
                            if args.serving_path == "indexed"
                            else "canonical_verified_pit_matches"
                        ), "Incorrect consistency scope"
                        sample["generation"] = result["generation_id"]
                        assert (
                            result["item_total"] == len(expected)
                            and result["total_relation"] == "exact"
                        ), "Incorrect exact total"
                        generation = customer["generations"][str(customer["serving_version"])]
                        assert (
                            result["generation_id"] == generation["construction"]["generation_id"]
                        ), "Foreign generation"
                        assert (
                            result["compiled_semantic_digest"]
                            == generation["ranking"]["compiled_semantic_digest"]
                        ), "Incorrect generation provenance"
                        assert result["items"] == [
                            {"item_id": r["item_id"], "title": r["title"]}
                            for r in expected[page * 20 : (page + 1) * 20]
                        ], "Canonical membership/title/order mismatch"
                        if body.get("facets"):
                            assert result["facets"]["source"] == [
                                {"value": customer["source"], "count": len(expected)}
                            ], "Source facet mismatch"
                            assert result["facets"]["category"] == expected_categories, (
                                "Category facet mismatch"
                            )
                            assert all(v["complete"] for v in result["facet_metadata"].values()), (
                                "Incomplete facet window"
                            )
                except (AssertionError, KeyError, TypeError, ValueError) as exc:
                    sample["violation"] = str(exc)
                except httpx.TransportError as exc:
                    sample["error"] = type(exc).__name__
                finally:
                    if release_cursor:
                        http_start = time.perf_counter()
                        try:
                            response = client.post(
                                "/v1/search/cursors/release",
                                json={"cursor": release_cursor},
                                headers=bearer,
                            )
                            sample["http"].append(
                                {
                                    "kind": "release",
                                    "start_offset_ms": (http_start - started) * 1000,
                                    "ms": (time.perf_counter() - http_start) * 1000,
                                    "status": response.status_code,
                                    "request_id": response.headers.get("x-request-id"),
                                }
                            )
                            if response.status_code != 204:
                                sample["release_failure"] = response.status_code
                        except httpx.TransportError as exc:
                            sample["release_failure"] = type(exc).__name__
                            sample["http"].append(
                                {
                                    "kind": "release",
                                    "start_offset_ms": (http_start - started) * 1000,
                                    "ms": (time.perf_counter() - http_start) * 1000,
                                    "status": "unavailable",
                                    "error": type(exc).__name__,
                                    "request_id": None,
                                }
                            )
                    sample["operation_ms"] = (time.perf_counter() - started) * 1000
                    with lock:
                        samples.append(sample)
                sequence += args.users
                turn += 1
                scheduled = time.perf_counter() + 1
                time.sleep(max(0, scheduled - time.perf_counter()))

    with ThreadPoolExecutor(args.users) as pool:
        futures = [pool.submit(user, n) for n in range(args.users)]
        for future in futures:
            future.result()
    elapsed = time.perf_counter() - begin
    successful = [
        s
        for s in samples
        if s["status"] == 200
        and not s.get("violation")
        and not s.get("release_failure")
        and not s.get("error")
    ]
    operation = [s["operation_ms"] for s in samples]
    http = [h["ms"] for s in samples for h in s["http"]]
    summary = {
        "workload_version": "phase1-five-cases-closed-loop-scheduling-v1",
        "serving_path": args.serving_path,
        "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "targets_sha256": hashlib.sha256((ROOT / "targets.json").read_bytes()).hexdigest(),
        "operation_p50_ms": percentile(operation, 0.50),
        "http_p50_ms": percentile(http, 0.50),
        "catalog_count": args.count,
        "users": args.users,
        "tenants": 3,
        "scheduled_seconds": args.seconds,
        "elapsed_seconds": elapsed,
        "attempted": len(samples),
        "successful": len(successful),
        "success_fraction": len(successful) / len(samples) if samples else 0,
        "successful_operations_per_second": len(successful) / elapsed,
        "operation_p95_ms": percentile(operation, 0.95),
        "operation_p99_ms": percentile(operation, 0.99),
        "http_p95_ms": percentile(http, 0.95),
        "http_p99_ms": percentile(http, 0.99),
        "scope": "One or two public search pages plus actual authenticated release; one-second think time; five fixed cases; clean paired workload, separately labeled from historical mixed-load profiles",
        "cases": {},
    }
    for case in ("identifier", "moderate", "broad", "facets", "pagination"):
        subset = [s for s in samples if s["case"] == case]
        summary["cases"][case] = {
            "operations": len(subset),
            "p95_ms": percentile([s["operation_ms"] for s in subset], 0.95),
            "p99_ms": percentile([s["operation_ms"] for s in subset], 0.99),
            "errors": sum(
                s["status"] != 200
                or bool(s.get("error") or s.get("violation") or s.get("release_failure"))
                for s in subset
            ),
        }
        summary["cases"][case]["success_fraction"] = (
            (len(subset) - summary["cases"][case]["errors"]) / len(subset) if subset else 0
        )
    summary["statuses"] = dict(Counter(str(s["status"]) for s in samples))
    summary["http_by_kind"] = {}
    for kind in ("first_search", "continuation", "release"):
        requests = [
            h
            for s in samples
            for h in s["http"]
            if (
                "release"
                if h["kind"] == "release"
                else "continuation"
                if h["page"]
                else "first_search"
            )
            == kind
        ]
        summary["http_by_kind"][kind] = {
            "requests": len(requests),
            "p95_ms": percentile([h["ms"] for h in requests], 0.95),
            "p99_ms": percentile([h["ms"] for h in requests], 0.99),
            "statuses": dict(Counter(str(h["status"]) for h in requests)),
        }
    summary["per_tenant"] = {}
    for customer in customers:
        subset = [s for s in samples if s["tenant"] == customer["tenant"]]
        summary["per_tenant"][customer["tenant"]] = {
            "operations": len(subset),
            "success_fraction": sum(s in successful for s in subset) / len(subset) if subset else 0,
            "p95_ms": percentile([s["operation_ms"] for s in subset], 0.95),
            "p99_ms": percentile([s["operation_ms"] for s in subset], 0.99),
        }
    summary["passed"] = (
        summary["success_fraction"] >= 0.99
        and summary["operation_p95_ms"] < 400
        and summary["operation_p99_ms"] < 800
        and all(
            t["success_fraction"] >= 0.99
            and t["p95_ms"] is not None
            and t["p95_ms"] < 400
            and t["p99_ms"] < 800
            for t in summary["per_tenant"].values()
        )
        and all(
            c["success_fraction"] >= 0.99
            and c["p95_ms"] is not None
            and c["p95_ms"] < 400
            and c["p99_ms"] < 800
            for c in summary["cases"].values()
        )
    )
    save(
        path,
        {"summary": summary, "samples": samples, "oracles": {"counts": [len(r) for r in oracles]}},
    )
    print(summary, flush=True)
    raise SystemExit(0 if summary["passed"] else 2)


if __name__ == "__main__":
    main()
