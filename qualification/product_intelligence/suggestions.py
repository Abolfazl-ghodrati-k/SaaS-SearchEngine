"""Offline product holdout with decision records separated from supplied labels."""

import json
import os
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from hashlib import file_digest
from pathlib import Path
from typing import Any

from qualification.product_intelligence.catalog import arguments, load
from scripts.build_experiment_fixture import write_json
from search_platform.category_intelligence.contracts import fingerprint
from search_platform.category_intelligence.profiles import (
    LoadedCategoryProfiles,
    ProfileProduct,
    profile_tokens,
)
from search_platform.product_intelligence.suggestions import (
    MODES,
    ProductSuggester,
    ProductSuggestion,
)


def partition(products: list[ProfileProduct]) -> tuple[list[ProfileProduct], list[ProfileProduct]]:
    """One deterministic partition per normalized title, even when model codes differ."""
    train: list[ProfileProduct] = []
    test: list[ProfileProduct] = []
    seen = set()
    for product in products:
        if product.item_id in seen or not product.category_ids:
            raise ValueError("Holdout needs unique labeled products")
        seen.add(product.item_id)
        group = fingerprint(["product-holdout-1", profile_tokens(product.title)])
        (test if int(group[7:15], 16) % 5 == 0 else train).append(product)
    if not test or not train:
        raise ValueError("Holdout requires two nonempty partitions")
    return train, test


def distance(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    shared = 0
    for i, j in zip(a, b):
        if i != j:
            break
        shared += 1
    return len(a) + len(b) - 2 * shared


def ratio(a: int, b: int) -> float | None:
    return round(a / b, 6) if b else None


@dataclass
class Metrics:
    counts: Counter[str] = field(default_factory=Counter)
    labels: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    support: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))

    def observe(
        self,
        row: ProductSuggestion,
        assigned: tuple[str, ...],
        paths: Mapping[str, tuple[str, ...]],
        support: Mapping[str, int],
    ) -> None:
        if row.assigned_category_ids or row.action not in ("abstain", "ambiguous", "suggest"):
            raise ValueError("Holdout decision contains a supplied category")
        counters = self.counts
        counters["total"] += 1
        counters[row.action] += 1
        known = max(support.get(c, 0) for c in assigned)
        bucket = self.support["0-3" if known < 4 else "4-19" if known < 20 else "20+"]
        bucket["total"] += 1
        for c in assigned:
            self.labels[c]["actual"] += 1
        counters["labels"] += len(assigned)
        if row.action != "suggest":
            return
        bucket["suggested"] += 1
        first = row.candidates[0]
        self.labels[first.category_id]["predicted"] += 1
        hit = int(first.category_id in assigned)
        self.labels[first.category_id]["true_positive"] += hit
        bucket["top1"] += hit
        counters["top1"] += hit
        counters["top3_labels"] += len(
            {c.category_id for c in row.candidates}.intersection(assigned)
        )
        counters["distance"] += min(distance(paths[c], first.path) for c in assigned)
        if first.confidence.strength == "high":
            counters["high"] += 1
            counters["high_correct"] += hit

    def summary(self) -> dict[str, Any]:
        n = self.counts
        f1 = [
            2 * c["true_positive"] / (c["actual"] + c["predicted"])
            for c in self.labels.values()
            if c["actual"]
        ]
        return {
            "counts": dict(n),
            "coverage": ratio(n["suggest"], n["total"]),
            "top1_accuracy": ratio(n["top1"], n["total"]),
            "precision_when_suggested": ratio(n["top1"], n["suggest"]),
            "high_precision": ratio(n["high_correct"], n["high"]),
            "top3_label_recall": ratio(n["top3_labels"], n["labels"]),
            "macro_f1": round(sum(f1) / len(f1), 6) if f1 else None,
            "mean_tree_distance_when_suggested": ratio(n["distance"], n["suggest"]),
            "support_buckets": {k: dict(v) for k, v in sorted(self.support.items())},
        }


def evaluate(
    bundle: LoadedCategoryProfiles, products: list[ProfileProduct], output: Path
) -> dict[str, Any]:
    train, test = partition(products)
    model = ProductSuggester(bundle, train)
    stats = {mode: Metrics() for mode in MODES}
    records = output / "suggestions.jsonl"
    with os.fdopen(
        os.open(records, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
    ) as stream:
        for p in sorted(test, key=lambda item: item.item_id):
            masked = p.model_copy(
                update={
                    "category_ids": (),
                    "attributes": tuple(
                        a for a in p.attributes if a.key in ("brand", "model", "material")
                    ),
                }
            )
            for row in model.compare_models(masked, bundle.snapshot.binding):
                stats[row.mode].observe(row, p.category_ids, model.paths, model.model.support)
                stream.write(row.model_dump_json() + "\n")
    with records.open("rb") as file:
        digest = file_digest(file, "sha256").hexdigest()
    write_json(
        output / "per-class.json",
        {mode: dict(s.labels) for mode, s in stats.items()},
        private=True,
        initial=True,
    )
    return {
        "schema_version": "1.0",
        "binding": bundle.snapshot.binding.model_dump(mode="json"),
        "model_revision": model.revision,
        "policy": model.model.policy.model_dump(mode="json"),
        "training_items": len(train),
        "holdout_items": len(test),
        "partition": "product-holdout-1, hash of normalized profile title tokens modulo 5",
        "holdout_ids_sha256": fingerprint(sorted(p.item_id for p in test)),
        "reference": "Supplied labels, not human relevance ratings",
        "modes": {mode: s.summary() for mode, s in stats.items()},
        "private_suggestions_sha256": digest,
    }


def main() -> None:
    args = arguments(__doc__ or "")
    bundle, products = load(args.sample, args.profiles, args.pins)
    result = evaluate(bundle, products, args.output)
    write_json(args.output / "summary.json", result, private=True, initial=True)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
