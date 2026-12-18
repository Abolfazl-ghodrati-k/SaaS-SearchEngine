"""Verify title discovery on seven prior failures and six targeted role checks."""

import argparse
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from qualification.relevance.p5_evaluation.brand_replay import rebuild_profiles
from qualification.relevance.p5_evaluation.collector import capture_predictions
from qualification.relevance.p5_evaluation.contracts import FrozenDataset
from qualification.relevance.p5_evaluation.replay import DATASET
from search_platform.category_intelligence.lexical_resolver import PersianCategoryResolver
from search_platform.category_intelligence.profile_store import write_profile_bundle
from search_platform.category_intelligence.profiles import ProfileRecipe

FAILURES = (
    "زعفران",
    "نبات زعفرانی چوبی",
    "فلاسک",
    "گلاب",
    "پازل ۱۰۰۰ تکه",
    "پسته خام درجه یک",
    "ماشین اصلاح وی جی ار",
)
# These are local role checks, kept separate from the benchmark.
CONTROLS = {
    "نبات زعفرانی": ["rural goods > مواد غذایی > شیرین کننده و نبات ارگانیک"],
    "عسل زعفرانی": ["rural goods > صبحانه محلی > عسل طبیعی"],
    "عسل زعفران": ["rural goods > صبحانه محلی > عسل طبیعی"],
    "کتاب تاریخ زعفران": ["book & stationary & art > کتاب تاریخ و جغرافیا"],
    "زعفرانی": [],
    "چوب ماهیگیری": ["travel > لوازم ماهیگیری"],
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", type=Path)
    parser.add_argument("sample", type=Path)
    args = parser.parse_args()
    _, bundle = rebuild_profiles(
        args.profiles, args.sample, ProfileRecipe(version="category-lexical-4"), "title-replay-1"
    )
    dataset = FrozenDataset.model_validate_json(DATASET.read_bytes())
    by_text = {q.text: q for q in dataset.queries}
    selected = [by_text[text] for text in FAILURES]
    expected = {
        q.text: dataset.expected_intents[q.query_id].acceptable_category_paths for q in selected
    }
    controls = [
        selected[0].model_copy(update={"query_id": f"title-control-{n}", "text": text})
        for n, text in enumerate(CONTROLS)
    ]
    expected.update(CONTROLS)
    with TemporaryDirectory() as work:
        root = Path(work)
        write_profile_bundle(root / "catalog", bundle)
        summary = root / "summary.json"
        summary.write_text(
            json.dumps({"catalog": {"binding": bundle.snapshot.binding.model_dump(mode="json")}})
        )
        results = asyncio.run(
            capture_predictions(
                dataset.model_copy(update={"queries": selected + controls}), root, summary
            )
        )
    decisions = {}
    for result in results.values():
        allowed = expected[result.text]
        if (
            not result.deterministic_replay
            or result.reason not in {"matched", "no_evidence", "insufficient_evidence"}
            or result.ranking_boost_applied != bool(allowed)
            or (allowed and len(result.predicted_category_paths) != 1)
            or not set(result.predicted_category_paths).issubset(allowed)
        ):
            raise ValueError(f"Title discovery regression for {result.text}: {result}")
        decisions[result.text] = {
            "source": result.query_id if result.text in FAILURES else "control",
            "status": result.status,
            "priority": result.predicted_category_paths,
        }
    print(
        json.dumps(
            {
                "resolver": PersianCategoryResolver([]).manifest.identity.revision,
                "profile": bundle.snapshot.profiles.artifact_sha256,
                "corpus": bundle.artifact.corpus_sha256,
                "title_phrases": len(bundle.artifact.title_phrases or ()),
                "decisions": decisions,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
