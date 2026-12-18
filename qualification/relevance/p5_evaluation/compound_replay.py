"""Replay only compound-label and Persian spacing cases against a verified title bundle."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from qualification.relevance.p5_evaluation.collector import capture_predictions
from qualification.relevance.p5_evaluation.contracts import FrozenDataset
from qualification.relevance.p5_evaluation.replay import DATASET
from search_platform.category_intelligence.lexical_resolver import PersianCategoryResolver

WARM = "beauty > پد و کیسه آب گرم"
GIFTS = "book & stationary & art > ملزومات هدیه > پاکت هدیه و ساک خرید"
CRAFTS = "book & stationary & art > دست سازه های هنری > جاشمعی، جاعودی و آباژور"
# The archived Step 3 schema 1.3 artifact keeps the product evidence fixed.
PROFILE_SHA256 = "fc286bb4188165069873f7a2609605305465caf5d19d1aa88d753a304b834e7a"
CASES = {
    "کیسه ابگرم طبی": WARM,
    "کیسه آب‌گرم": WARM,
    "کیسه آب گرم": WARM,
    "کیسه آبگرم": WARM,
    "کیسهآبگرم": WARM,
    "کیسه اب گرم طبی": WARM,
    "كيسه آبگرم طبی": WARM,
    "پد و کیسه آب گرم": WARM,
    "کیسه آب گرم طبی": WARM,
    "کیسه خواب": None,
    "کیسه": None,
    "کیسه آب": None,
    "آب گرم": None,
    "کیسه زباله": None,
    "کیسه ابگرم ناشناخته": None,
    "پد": None,
    "پاکت هدیه": GIFTS,
    "پاکتهدیه": GIFTS,
    "ساک خرید": GIFTS,
    "ساکخرید": GIFTS,
    "جا شمعی": CRAFTS,
    "جا‌عودی": CRAFTS,
    "آباژور": CRAFTS,
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", type=Path)
    args = parser.parse_args()
    root = args.profiles
    if hashlib.sha256((root / "catalog/profiles.json").read_bytes()).hexdigest() != PROFILE_SHA256:
        raise ValueError("Expected the archived Step 3 Digikala title profile")
    dataset = FrozenDataset.model_validate_json(DATASET.read_bytes())
    original = next(q for q in dataset.queries if q.query_id == "p5eval-016")
    queries = [
        original
        if original.text == text
        else original.model_copy(update={"query_id": f"compound-{n}", "text": text})
        for n, text in enumerate(CASES)
    ]
    outputs = asyncio.run(
        capture_predictions(
            dataset.model_copy(update={"queries": queries}), root, root / "summary.json"
        )
    )
    if original.text not in CASES or {r.text for r in outputs.values()} != CASES.keys():
        raise ValueError("Incomplete compound replay")
    decisions = {}
    for result in outputs.values():
        expected = CASES[result.text]
        if (
            not result.deterministic_replay
            or result.reason
            not in {"matched", "no_evidence", "insufficient_evidence", "multiple_categories"}
            or result.ranking_boost_applied != bool(expected)
            or (expected and result.predicted_category_paths != [expected])
            or (not expected and WARM in result.predicted_category_paths)
        ):
            raise ValueError(f"Compound regression for {result.text}: {result}")
        decisions[result.text] = {"status": result.status, "priority": expected}
    print(
        json.dumps(
            {
                "resolver": PersianCategoryResolver([]).manifest.identity.revision,
                "profile": "sha256:" + PROFILE_SHA256,
                "decisions": decisions,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
