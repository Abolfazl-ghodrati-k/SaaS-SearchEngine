"""Offline attribute coverage and equal-score ordering controls on a frozen sample."""

import asyncio
import json
from collections import Counter
from typing import Any

from qualification.product_intelligence.catalog import arguments, load
from scripts.build_experiment_fixture import write_json
from search_platform.category_intelligence.contracts import fingerprint
from search_platform.category_intelligence.profiles import LoadedCategoryProfiles, ProfileProduct
from search_platform.category_intelligence.ranking import CategoryRankingService
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.product_intelligence.attributes import AttributeExtractor, words
from search_platform.product_intelligence.preferences import prepare, rank
from search_platform.tenancy.authentication import Claims


async def run(bundle: LoadedCategoryProfiles, products: list[ProfileProduct]) -> dict[str, Any]:
    snapshot = bundle.snapshot
    scope = snapshot.profiles.scope
    extractor = AttributeExtractor.from_catalog(snapshot, products)
    coverage: Counter[str] = Counter()
    for product in products:
        coverage.update(f"{s.field}.{s.origin}" for s in extractor.product(product))
    claims = Claims(
        sub="offline-preferences",
        tenant_id=scope.tenant_id,
        source_id=scope.source_ids[0],
        credential_version=1,
        exp=1900000900,
        iat=1900000000,
        nbf=1900000000,
    )
    generation = {
        "generation_id": scope.generation_id,
        "version": scope.generation_version,
        "epoch": scope.generation_epoch,
    }
    resolver = CategoryRankingService([bundle])
    checks = []
    try:
        for q in ["کفش مشکی", "کفش سفید", "شامپو سبز", "خودکار آبی"]:
            request = ContextualFirst(q=q)
            category = await resolver.resolve(claims, generation, request)
            plan = prepare(extractor, request, category)
            if plan is None:
                raise ValueError(f"No supported plan for {q}")
            terms = set(words(q))
            pool = [(p, 1.0) for p in products if terms.intersection(words(p.title))]
            rows = rank(extractor, request, plan, pool)
            if {r.item_id for r in rows} != {p.item_id for p, _ in pool} or len(rows) != len(pool):
                raise ValueError("The offline ranker changed eligibility")
            if [r.category_match for r in rows] != sorted(
                (r.category_match for r in rows), reverse=True
            ):
                raise ValueError("Attribute scoring crossed a category boundary")
            outcomes = [r.comparisons[0].outcome for r in rows if r.category_match]
            order = ["match", "alternative", "unknown", "mismatch"]
            if not outcomes or outcomes != sorted(outcomes, key=order.index):
                raise ValueError("Unexpected equal-score ordering")
            checks.append(
                {
                    "query": q,
                    "pool": len(pool),
                    "in_category": len(outcomes),
                    "outcomes": dict(Counter(outcomes)),
                    "plan": plan.version,
                    "ordered_ids_sha256": fingerprint([r.item_id for r in rows]),
                }
            )
    finally:
        if not await resolver.aclose():
            raise RuntimeError("Resolver did not drain")
    return {
        "schema_version": "1.0",
        "products": len(products),
        "binding": snapshot.binding.model_dump(mode="json"),
        "extractor": extractor.revision,
        "coverage": dict(coverage),
        "controls": checks,
        "method": "Title token overlap, equal lexical scores. These controls check ordering only.",
    }


def main() -> None:
    args = arguments(__doc__ or "")
    bundle, products = load(args.sample, args.profiles, args.pins)
    result = asyncio.run(run(bundle, products))
    write_json(args.output / "summary.json", result, private=True, initial=True)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
