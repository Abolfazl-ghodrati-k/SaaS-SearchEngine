"""Re-evaluate both Step 9 cohorts and run paired searches on a disposable title index."""

import argparse
import asyncio
import hashlib
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from qualification.relevance.p5_evaluation.brand_replay import sample_products
from qualification.relevance.p5_evaluation.collector import capture_predictions
from qualification.relevance.p5_evaluation.contracts import FrozenDataset
from qualification.relevance.p5_evaluation.replay import ARTIFACTS, DATASET
from qualification.relevance.p5_evaluation.step9 import EVIDENCE, FRESH, category, evaluate
from search_platform.category_intelligence.contracts import CategoryBinding
from search_platform.category_intelligence.profile_store import load_profile_bundle
from search_platform.category_intelligence.ranking import CategoryRankingService, apply_boost
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.search.category_meanings import MeaningPage
from search_platform.search.normalization import legacy_analysis
from search_platform.tenancy.authentication import Claims


def seed(client, index, raw, bundle):
    paths = {p.category_id: p.path for p in bundle.artifact.profiles}
    batch = []

    def flush():
        payload = (
            client.post(
                f"/{index}/_bulk",
                content=("\n".join(batch) + "\n").encode(),
                headers={"content-type": "application/x-ndjson"},
            )
            .raise_for_status()
            .json()
        )
        if payload["errors"]:
            raise ValueError("Incomplete indexing")
        batch.clear()

    for item in sample_products(raw, bundle.snapshot.binding.scope):
        ids = sorted({ancestor for i in item.category_ids for ancestor in paths[i]})
        batch.extend(
            (
                json.dumps({"create": {"_id": item.item_id}}),
                json.dumps(
                    {"item_id": item.item_id, "title": item.title, "category_ids": ids},
                    ensure_ascii=False,
                ),
            )
        )
        if len(batch) >= 1000:
            flush()
    if batch:
        flush()
    client.post(f"/{index}/_refresh").raise_for_status()
    if client.get(f"/{index}/_count").raise_for_status().json()["count"] != 50000:
        raise ValueError("Incomplete catalog")


def search(client, index, text, plan):
    body = {
        "query": {
            "bool": {
                "should": [{"match": {"title": text}}],
                "minimum_should_match": 1,
                "filter": [],
            }
        },
        "sort": [{"_score": "desc"}, {"item_id": "asc"}],
        "size": 25,
        "track_total_hits": True,
        "_source": ["item_id", "title"],
    }
    if plan:
        body = apply_boost(body, plan)
    groups = ()
    if plan and plan.schema_version == "category-meanings-1":
        groups = plan.category_ids
        MeaningPage(groups, 25, 0).prepare(body, None, body["_source"])
    response = client.post(f"/{index}/_search", json=body).raise_for_status().json()
    if response["timed_out"] or response["_shards"]["failed"]:
        raise ValueError("Incomplete search response")
    hits = response["hits"]
    items = {}
    for n in range(len(groups)):
        bucket = response["aggregations"][f"meaning_{n}"]["best"]["hits"]["hits"]
        picks = [h for h in bucket if h["_id"] not in items][:2]
        items.update({h["_id"]: h["_source"]["title"] for h in picks})
    items.update({h["_id"]: h["_source"]["title"] for h in hits["hits"]})
    return {
        "total": hits["total"]["value"],
        "ids": list(items)[:10],
        "titles": list(items.values())[:10],
    }


async def collect(root, client, index, bundle, archive):
    dataset = FrozenDataset.model_validate_json(DATASET.read_bytes())
    fresh = json.loads(FRESH.read_bytes())
    texts = {k: r["query"] for k, r in archive["rows"].items()}
    for text in (
        "گلدون",
        "زعفرون",
        "ریمیل ضد آب",
        "شلوار لی زنانه",
        "سیم ویولن",
        "قاب گوشی",
        "کیف لپ تاپ",
    ):
        if text not in texts.values():
            texts[f"control-{len(texts)}"] = text
    queries = [
        dataset.queries[0].model_copy(update={"query_id": k, "text": v}) for k, v in texts.items()
    ]
    decisions = await capture_predictions(
        dataset.model_copy(update={"queries": queries}), root, root / "summary.json"
    )
    scope = bundle.snapshot.binding.scope
    generation = {
        "generation_id": scope.generation_id,
        "version": scope.generation_version,
        "epoch": scope.generation_epoch,
    }
    claims = Claims(
        sub="context-replay",
        tenant_id=scope.tenant_id,
        source_id=scope.source_ids[0],
        credential_version=1,
        exp=1900000900,
        iat=1900000000,
        nbf=1900000000,
    )
    service = CategoryRankingService([bundle])
    rows = {}
    try:
        for key, text in texts.items():
            decision = decisions[key]
            plan = await service.resolve(claims, generation, ContextualFirst(q=text))
            if not decision.deterministic_replay or bool(plan) != decision.ranking_boost_applied:
                raise ValueError(f"Unstable decision at {key}")
            ids = sorted(plan.category_ids) if plan else []
            if ids != sorted(decision.predicted_category_ids if plan else []):
                raise ValueError(f"Plan drift at {key}")
            outcome = "control"
            if key in dataset.expected_intents:
                intent = dataset.expected_intents[key]
                outcome = category(
                    ids,
                    intent.acceptable_category_ids,
                    intent.acceptable_category_family,
                    intent.should_abstain,
                )
            elif key.startswith("fresh-"):
                leaves = [bundle.snapshot.taxonomy.by_id[i].label for i in ids]
                outcome = category(leaves, fresh[text], [], not fresh[text])
            lexical = search(client, index, text, None)
            ranked = search(client, index, text, plan) if plan else lexical
            if ranked["total"] < lexical["total"]:
                raise ValueError("Lost lexical matches")
            rows[key] = dict(
                query=text,
                outcome=outcome,
                ids=ids,
                paths=decision.predicted_category_paths,
                schema=plan.schema_version if plan else None,
                context=plan.title_context if plan else None,
                a=lexical,
                b=ranked,
            )
    finally:
        if not await service.aclose():
            raise RuntimeError("Unfinished predictions")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", type=Path)
    parser.add_argument("sample", type=Path)
    parser.add_argument("endpoint")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    url = urlsplit(args.endpoint)
    if url.hostname != "127.0.0.1" or url.scheme != "http" or not url.port:
        raise ValueError("Use an isolated loopback node")
    evaluate()  # Check the immutable query sets, scores, and judgment hashes.
    archive = json.loads(EVIDENCE.read_bytes())
    manifest = json.loads((ARTIFACTS / "environment_manifest.json").read_bytes())
    raw = args.sample.read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest["sample_sha256"]:
        raise ValueError("Unexpected product sample")
    binding = CategoryBinding.model_validate_json(
        json.dumps(json.loads((args.profiles / "summary.json").read_bytes())["catalog"]["binding"])
    )
    bundle = load_profile_bundle(args.profiles / "catalog", binding)
    if bundle.snapshot.profiles.artifact_sha256 != "sha256:" + archive["profile"]:
        raise ValueError("Unexpected profile")
    index = "p5-context-" + uuid4().hex
    with httpx.Client(base_url=args.endpoint, trust_env=False, timeout=60) as client:
        client.put(
            "/" + index,
            json={
                "settings": {
                    "analysis": legacy_analysis("1.1"),
                    "number_of_shards": 1,
                    "number_of_replicas": 0,
                    "refresh_interval": "-1",
                },
                "mappings": {
                    "properties": {
                        "title": {"type": "text", "analyzer": "catalog_text_v2"},
                        "item_id": {"type": "keyword"},
                        "category_ids": {"type": "keyword"},
                    }
                },
            },
        ).raise_for_status()
        try:
            seed(client, index, raw, bundle)
            rows = asyncio.run(collect(args.profiles, client, index, bundle, archive))
        finally:
            client.delete("/" + index).raise_for_status()
    with args.output.open("x") as f:
        json.dump(rows, f, ensure_ascii=False)
    for prefix in ("p5eval-", "fresh-", "control-"):
        group = [r for k, r in rows.items() if k.startswith(prefix)]
        print(
            prefix,
            len(group),
            Counter(r["outcome"] for r in group),
            "changed",
            sum(r["a"]["ids"] != r["b"]["ids"] for r in group),
        )
    print(
        "Lexical parity with Step 9",
        sum(
            r["a"]["ids"] == rows[k]["a"]["ids"] and r["a"]["total"] == rows[k]["a"]["total"]
            for k, r in archive["rows"].items()
        ),
    )
    for r in rows.values():
        if r["context"] and r["schema"] == "category-corrected-1" or r["outcome"] == "control":
            print(r["query"], r["paths"], r["a"]["total"], r["b"]["total"], r["b"]["titles"][:1])


if __name__ == "__main__":
    main()
