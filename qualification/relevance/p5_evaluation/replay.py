"""Compare category decisions on the frozen Step 6 profile without rejudging pages."""

import argparse
import asyncio
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from qualification.relevance.p5_evaluation.collector import capture_predictions
from qualification.relevance.p5_evaluation.contracts import (
    ExpectedIntent,
    FrozenDataset,
    PredictorOutput,
)
from search_platform.category_intelligence.lexical_resolver import PersianCategoryResolver

ROOT = Path(__file__).parent
DATASET = ROOT.parent / "datasets" / "p5-category-eval-queries-v1.json"
ARTIFACTS = ROOT / "artifacts"


def outcome(intent: ExpectedIntent, prediction: PredictorOutput) -> str:
    """Apply the ranking gate before checking the benchmark's accepted-ID overlap."""
    if not prediction.ranking_boost_applied:
        return "fallback"
    ids = set(prediction.predicted_category_ids)
    if not intent.should_abstain:
        if ids.intersection(intent.acceptable_category_ids):
            return "exact"
        if ids.intersection(intent.acceptable_category_family):
            return "family"
    return "error"


def compare(
    dataset: FrozenDataset, before: dict[str, PredictorOutput], after: dict[str, PredictorOutput]
) -> dict[str, Any]:
    rows = []
    for q in dataset.queries:
        k = q.query_id
        a, b = before[k], after[k]
        intent = dataset.expected_intents[k]
        for pred in (a, b):
            if (
                (pred.query_id, pred.text) != (k, q.text)
                or not pred.deterministic_replay
                or pred.reason
                not in ("matched", "multiple_categories", "no_evidence", "insufficient_evidence")
            ):
                raise ValueError(f"Unreliable prediction capture for {k}: {pred.reason}")
        rows.append(
            dict(
                query_id=k,
                text=q.text,
                split=q.split,
                before=outcome(intent, a),
                after=outcome(intent, b),
                old_ids=a.predicted_category_ids,
                new_ids=b.predicted_category_ids,
                old_paths=a.predicted_category_paths,
                new_paths=b.predicted_category_paths,
            )
        )
    summary = {}
    for split in ("dev", "test", "all"):
        subset = [r for r in rows if split == "all" or r["split"] == split]
        counts = {}
        for side in ("before", "after"):
            c = Counter(r[side] for r in subset)
            n = len(subset) - c["fallback"]
            counts[side] = dict(
                eligible=n,
                exact=c["exact"],
                family_only=c["family"],
                errors=c["error"],
                fallback=c["fallback"],
                coverage=n / len(subset) if subset else None,
                family_precision=(n - c["error"]) / n if n else None,
            )
        summary[split] = dict(queries=len(subset), **counts)
    return dict(
        summary=summary,
        changes=[r for r in rows if r["before"] != r["after"] or r["old_ids"] != r["new_ids"]],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", type=Path)
    args = parser.parse_args()
    manifest = json.loads((ARTIFACTS / "environment_manifest.json").read_bytes())
    summary = args.profiles / "summary.json"
    digest = (
        "sha256:"
        + hashlib.sha256((args.profiles / "catalog/profiles.json").read_bytes()).hexdigest()
    )
    if (
        digest != manifest["artifact_sha256"]
        or json.loads(summary.read_bytes())["catalog"]["binding"] != manifest["profiles_binding"]
    ):
        raise ValueError("Profiles do not match the frozen capture")
    raw = DATASET.read_bytes()
    dataset = FrozenDataset.model_validate_json(raw)
    baseline = (ARTIFACTS / "predictions.json").read_bytes()
    before = {k: PredictorOutput.model_validate(v) for k, v in json.loads(baseline).items()}
    after = asyncio.run(capture_predictions(dataset, args.profiles, summary))
    report = compare(dataset, before, after)
    report.update(
        profile_sha256=digest,
        dataset_sha256=hashlib.sha256(raw).hexdigest(),
        baseline_sha256=hashlib.sha256(baseline).hexdigest(),
        revision=PersianCategoryResolver([]).manifest.identity.revision,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
