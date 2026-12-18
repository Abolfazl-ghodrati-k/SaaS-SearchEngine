"""Verify the focused Digikala capacity cases on a private, rebuilt tenant bundle."""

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

SHELTER = "travel > لوازم کمپینگ > تجهیزات اسکان"
PLAY = "toys and kids > چادر بازی کودک"
# One development item plus spelling variants and local controls. These are
# regression expectations, separate from the frozen benchmark and its metrics.
CASES = {
    "چادر ۴ نفره": SHELTER,
    "چادر ۴نفره": SHELTER,
    "چادر بازی کودک": PLAY,
    "چادر بازی کودک ۴ نفره": PLAY,
    "چادر بازی": PLAY,
    "چادر": None,
    "۴ نفره": None,
    "چادر نامعلوم ۴ نفره": None,
    "چراغ آویز چادر ۴نفره": None,
    "چادر 4 نفره": SHELTER,
    "چادر ٤نفره": SHELTER,
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", type=Path)
    parser.add_argument("sample", type=Path)
    args = parser.parse_args()
    _, bundle = rebuild_profiles(
        args.profiles, args.sample, ProfileRecipe(version="category-lexical-3"), "measured-replay-1"
    )
    dataset = FrozenDataset.model_validate_json(DATASET.read_bytes())
    original = next(q for q in dataset.queries if q.query_id == "p5eval-038")
    queries = [
        original.model_copy(update={"query_id": f"capacity-{n}", "text": text})
        for n, text in enumerate(CASES)
    ]
    with TemporaryDirectory() as work:
        root = Path(work)
        write_profile_bundle(root / "catalog", bundle)
        summary = root / "summary.json"
        summary.write_text(
            json.dumps({"catalog": {"binding": bundle.snapshot.binding.model_dump(mode="json")}})
        )
        results = asyncio.run(
            capture_predictions(dataset.model_copy(update={"queries": queries}), root, summary)
        )
    decisions = {}
    for result in results.values():
        expected = CASES[result.text]
        if (
            not result.deterministic_replay
            or result.reason
            not in {"matched", "multiple_categories", "insufficient_evidence", "no_evidence"}
            or result.ranking_boost_applied != bool(expected)
            or (expected and result.predicted_category_paths != [expected])
        ):
            raise ValueError(f"Capacity regression for {result.text}: {result}")
        decisions[result.text] = {
            "status": result.status,
            "priority": result.predicted_category_paths if result.ranking_boost_applied else [],
        }
    print(
        json.dumps(
            {
                "resolver": PersianCategoryResolver([]).manifest.identity.revision,
                "profile": bundle.snapshot.profiles.artifact_sha256,
                "corpus": bundle.artifact.corpus_sha256,
                "measured_terms": len(bundle.artifact.measured_terms or ()),
                "decisions": decisions,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
