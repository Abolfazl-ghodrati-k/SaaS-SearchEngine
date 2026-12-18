"""Rebuild a private brand-enabled bundle from the archived Step 6 source sample."""

import argparse
import asyncio
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

from qualification.relevance.category_evidence import direct_ids
from qualification.relevance.p5_evaluation.collector import capture_predictions
from qualification.relevance.p5_evaluation.contracts import FrozenDataset, PredictorOutput
from qualification.relevance.p5_evaluation.replay import ARTIFACTS, DATASET, compare
from search_platform.category_intelligence.contracts import CatalogScope, CategoryBinding
from search_platform.category_intelligence.lexical_resolver import PersianCategoryResolver
from search_platform.category_intelligence.profile_store import (
    load_profile_bundle,
    write_profile_bundle,
)
from search_platform.category_intelligence.profiles import (
    LoadedCategoryProfiles,
    ProfileAttribute,
    ProfileProduct,
    ProfileRecipe,
    build_profiles,
)


def sample_products(raw: bytes, scope: CatalogScope) -> Iterator[ProfileProduct]:
    for row in json.loads(raw):
        yield ProfileProduct(
            tenant_id=scope.tenant_id,
            source_id=scope.source_ids[0],
            generation_id=scope.generation_id,
            item_id=row["item_id"],
            title=row["title"],
            category_ids=tuple(direct_ids(row)),
            attributes=tuple(
                ProfileAttribute(key=a["key"], values=(a["text"],))
                for a in row["source_attributes"]
                if a["kind"] == "text"
            ),
        )


def focused_queries(dataset: FrozenDataset) -> FrozenDataset:
    """Keep the original intents and add a word-order check for the mascara brand."""
    by_text = {q.text: q for q in dataset.queries}
    queries = [by_text[t] for t in ("ریمل مای", "رنگ مو لورآل", "پیانو", "صندل سفید")]
    intents = {q.query_id: dataset.expected_intents[q.query_id] for q in queries}
    reverse = queries[0].model_copy(update={"query_id": "brand-reverse", "text": "مای ریمل"})
    intents[reverse.query_id] = intents[queries[0].query_id].model_copy(
        update={"query_id": reverse.query_id}
    )
    return dataset.model_copy(update={"queries": [*queries, reverse], "expected_intents": intents})


def verify_brand_cases(dataset: FrozenDataset, results: dict[str, PredictorOutput]) -> None:
    for q in dataset.queries:
        result = results[q.query_id]
        intent = dataset.expected_intents[q.query_id]
        has_brand = q.text not in {"پیانو", "صندل سفید"}
        if (
            not set(result.predicted_category_ids).intersection(intent.acceptable_category_ids)
            or any(("brand" in c.evidence_reasons) != has_brand for c in result.candidates)
            or (q.text != "صندل سفید" and not result.ranking_boost_applied)
            or (q.text == "صندل سفید" and len(result.predicted_category_ids) < 2)
        ):
            raise ValueError(f"Brand regression for {q.text}")


def rebuild_profiles(
    profiles: Path, sample: Path, recipe: ProfileRecipe, revision: str
) -> tuple[LoadedCategoryProfiles, LoadedCategoryProfiles]:
    manifest = json.loads((ARTIFACTS / "environment_manifest.json").read_bytes())
    original = CategoryBinding.model_validate_json(json.dumps(manifest["profiles_binding"]))
    raw = sample.read_bytes()
    summary = profiles / "summary.json"
    if (
        hashlib.sha256(raw).hexdigest() != manifest["sample_sha256"]
        or json.loads(summary.read_bytes())["catalog"]["binding"] != manifest["profiles_binding"]
    ):
        raise ValueError("Replay requires the exact Step 6 sample and profiles")
    old = load_profile_bundle(profiles / "catalog", original)
    new = build_profiles(
        original.scope,
        old.snapshot.taxonomy,
        sample_products(raw, original.scope),
        corpus_revision=old.artifact.corpus_revision,
        revision=revision,
        recipe=recipe,
    )
    if (
        old.artifact.corpus_sha256 != new.artifact.corpus_sha256
        or old.artifact.profiles != new.artifact.profiles
    ):
        raise ValueError("Product evidence differs from the original capture")
    return old, new


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", type=Path)
    parser.add_argument("sample", type=Path)
    parser.add_argument("--full", action="store_true", help="Run all benchmark queries for Step 9")
    args = parser.parse_args()
    summary = args.profiles / "summary.json"
    old, new = rebuild_profiles(
        args.profiles, args.sample, ProfileRecipe(version="category-lexical-2"), "brand-replay-1"
    )
    dataset = FrozenDataset.model_validate_json(DATASET.read_bytes())
    if not args.full:
        dataset = focused_queries(dataset)
    before = asyncio.run(capture_predictions(dataset, args.profiles, summary))
    with TemporaryDirectory() as work:
        root = Path(work)
        write_profile_bundle(root / "catalog", new)
        summary = root / "summary.json"
        summary.write_text(
            json.dumps({"catalog": {"binding": new.snapshot.binding.model_dump(mode="json")}})
        )
        after = asyncio.run(capture_predictions(dataset, root, summary))
    report = compare(dataset, before, after)
    if not args.full:
        verify_brand_cases(dataset, after)
        report["focused_results"] = [
            prediction.model_dump(exclude={"elapsed_ms"}) for prediction in after.values()
        ]
    report.update(
        revision=PersianCategoryResolver([]).manifest.identity.revision,
        dataset_sha256=hashlib.sha256(DATASET.read_bytes()).hexdigest(),
        corpus_sha256=new.artifact.corpus_sha256,
        before_profile=old.snapshot.profiles.artifact_sha256,
        after_profile=new.snapshot.profiles.artifact_sha256,
        brand_labels=len(new.artifact.brands or ()),
        brand_evidence_queries=[
            q.text
            for q in dataset.queries
            if any("brand" in c.evidence_reasons for c in after[q.query_id].candidates)
        ],
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
