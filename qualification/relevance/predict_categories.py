"""Offline Persian query-category capture over independently pinned P5 bundles."""

import argparse
import asyncio
import json
import statistics
import time
from collections import Counter
from pathlib import Path

from scripts.build_experiment_fixture import write_json
from search_platform.category_intelligence.contracts import (
    CategoryBinding,
    CategoryQuery,
    fingerprint,
)
from search_platform.category_intelligence.lexical_resolver import PersianCategoryResolver
from search_platform.category_intelligence.profile_store import load_profile_bundle
from search_platform.category_intelligence.resolver import CategoryResolverRunner
from search_platform.tenancy.authentication import Claims

QUERIES = Path(__file__).with_name("datasets") / "category-prediction-queries-v1.json"


async def capture(args: argparse.Namespace) -> dict:
    expected = json.loads(args.expected_summary.read_bytes())
    expected = expected.get("live_fixture", expected)
    bundles = {
        name: load_profile_bundle(
            args.profiles / name,
            CategoryBinding.model_validate_json(json.dumps(expected[name]["binding"])),
        )
        for name in ("catalog", "names-only")
    }
    queries = json.loads(QUERIES.read_bytes())
    resolver = PersianCategoryResolver(bundles.values())
    runner = CategoryResolverRunner(resolver)
    records = []
    errors = []
    try:
        for mode, bundle in bundles.items():
            scope = bundle.snapshot.profiles.scope
            claim = Claims(
                sub="private-category-qualification",
                tenant_id=scope.tenant_id,
                source_id=scope.source_ids[0],
                credential_version=1,
                exp=1900000900,
                iat=1900000000,
                nbf=1900000000,
            )
            for item in queries:
                query = CategoryQuery(
                    text=item["text"],
                    protected_identifier=item.get("protected_identifier", False),
                    explicit_category_ids=(bundle.snapshot.taxonomy.nodes[0].category_id,)
                    if item.get("explicit_category")
                    else (),
                )
                started = time.perf_counter()
                result = await runner.resolve(
                    claim, query, bundle.snapshot.binding, bundle.snapshot
                )
                elapsed = 1000 * (time.perf_counter() - started)
                repeated = await runner.resolve(
                    claim, query, bundle.snapshot.binding, bundle.snapshot
                )
                if repeated != result:
                    errors.append(
                        {"mode": mode, "query_id": item["id"], "error": "nondeterministic"}
                    )
                if item.get("must_abstain") and result.status != "abstained":
                    errors.append(
                        {"mode": mode, "query_id": item["id"], "error": "failed_abstention_control"}
                    )
                if item.get("reason") and result.reason != item["reason"]:
                    errors.append(
                        {"mode": mode, "query_id": item["id"], "error": "incorrect_control_reason"}
                    )
                labels = {
                    c.category_id: [bundle.snapshot.taxonomy.by_id[p].label for p in c.path]
                    for c in (result.family.members if result.family else result.candidates)
                }
                records.append(
                    {
                        "mode": mode,
                        "query_id": item["id"],
                        "text": item["text"],
                        "elapsed_ms": round(elapsed, 4),
                        "prediction": result.model_dump(mode="json"),
                        "paths": labels,
                    }
                )
    finally:
        if not await runner.aclose():
            raise RuntimeError("Category qualification left outstanding adapter work")
    summary = {
        "schema_version": "1.0",
        "queries": len(queries),
        "records": len(records),
        "queries_sha256": fingerprint(queries),
        "resolver": resolver.manifest.model_dump(mode="json"),
        "errors": errors,
        "judgments": "unreviewed",
        "modes": {},
    }
    for mode in bundles:
        rows = [r for r in records if r["mode"] == mode]
        timings = sorted(r["elapsed_ms"] for r in rows)
        summary["modes"][mode] = {
            "statuses": dict(Counter(r["prediction"]["status"] for r in rows)),
            "reasons": dict(Counter(r["prediction"]["reason"] for r in rows)),
            "median_ms": statistics.median(timings),
            "p95_ms": timings[min(len(timings) - 1, int(len(timings) * 0.95))],
            "binding": bundles[mode].snapshot.binding.model_dump(mode="json"),
        }
    args.output.mkdir(mode=0o700)
    write_json(args.output / "records.json", records, private=True, initial=True)
    write_json(args.output / "summary.json", summary, private=True, initial=True)
    if errors:
        raise RuntimeError("Category capture retained failed controls; inspect private records")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected-summary", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("Use a new private capture directory")
    print(json.dumps(asyncio.run(capture(args)), ensure_ascii=False))


if __name__ == "__main__":
    main()
