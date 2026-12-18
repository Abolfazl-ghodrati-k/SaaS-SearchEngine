"""Check just the Step 5 category combinations against the frozen Digikala evidence."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from qualification.relevance.p5_evaluation.collector import capture_predictions
from qualification.relevance.p5_evaluation.contracts import FrozenDataset
from qualification.relevance.p5_evaluation.replay import DATASET

EVIDENCE = (
    Path(__file__).resolve().parents[3]
    / "docs/p5/evidence/category-combinations-focused-20261213.json"
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", type=Path)
    root = parser.parse_args().profiles
    report = json.loads(EVIDENCE.read_text(encoding="utf-8"))
    digest = hashlib.sha256((root / "catalog/profiles.json").read_bytes()).hexdigest()
    if report["profile"] != "sha256:" + digest:
        raise ValueError("Expected the archived Digikala title profile")
    cases = report["queries"]
    dataset = FrozenDataset.model_validate_json(DATASET.read_bytes())
    original = {q.text: q for q in dataset.queries}
    queries = [
        original.get(text)
        or dataset.queries[0].model_copy(update={"query_id": f"combination-{i}", "text": text})
        for i, text in enumerate(cases)
    ]
    outputs = asyncio.run(
        capture_predictions(
            dataset.model_copy(update={"queries": queries}), root, root / "summary.json"
        )
    )
    if {r.text for r in outputs.values()} != cases.keys():
        raise ValueError("Incomplete combination replay")
    for result in outputs.values():
        expected = cases[result.text]
        if (
            not result.deterministic_replay
            or result.status != expected["status"]
            or result.family_label != expected["family"]
            or result.predicted_category_paths != expected["paths"]
            or result.ranking_boost_applied != bool(expected["plan"])
        ):
            raise ValueError(f"Combination regression for {result.text}: {result}")
    print(f"{len(outputs)} repeated category decisions matched the focused evidence.")


if __name__ == "__main__":
    main()
