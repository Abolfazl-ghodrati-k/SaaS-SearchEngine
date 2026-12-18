"""Verify held-out product records and repeat the rules on an independent names-only bundle."""

import argparse
import json
from collections import Counter
from hashlib import file_digest
from pathlib import Path
from typing import Any

from qualification.product_intelligence.catalog import load
from qualification.product_intelligence.suggestions import Metrics, partition
from scripts.build_experiment_fixture import write_json
from search_platform.category_intelligence.contracts import CategoryBinding, fingerprint
from search_platform.category_intelligence.profile_store import load_profile_bundle
from search_platform.category_intelligence.profiles import LoadedCategoryProfiles, ProfileProduct
from search_platform.product_intelligence.product_model import product_features
from search_platform.product_intelligence.suggestions import (
    MODES,
    ProductSuggester,
    ProductSuggestion,
)


def verify(
    catalog: LoadedCategoryProfiles,
    names: LoadedCategoryProfiles,
    products: list[ProfileProduct],
    capture: Path,
) -> dict[str, Any]:
    summary = json.loads((capture / "summary.json").read_bytes())
    binding = catalog.snapshot.binding
    if (
        names.snapshot.binding.scope != binding.scope
        or names.snapshot.taxonomy.version != binding.taxonomy_version
        or names.artifact.products
        or summary["binding"] != binding.model_dump(mode="json")
    ):
        raise ValueError("Mismatched catalog, names-only or capture binding")
    train, test = partition(products)
    support = Counter(c for item in train for c in item.category_ids)
    if (
        len(train) != summary["training_items"]
        or len(test) != summary["holdout_items"]
        or fingerprint(sorted(p.item_id for p in test)) != summary["holdout_ids_sha256"]
    ):
        raise ValueError("Holdout differs from capture")
    cold = ProductSuggester(names)
    stats = {mode: Metrics() for mode in MODES}
    cold_stats = Metrics()
    coordinated: Counter[str] = Counter()
    records = capture / "suggestions.jsonl"
    with records.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != summary["private_suggestions_sha256"]:
            raise ValueError("Suggestion capture digest mismatch")
    with records.open("rb") as stream:
        for p in sorted(test, key=lambda item: item.item_id):
            title_only = p.model_copy(update={"category_ids": (), "attributes": ()})
            decision = cold.predict(title_only, names.snapshot.binding)
            cold_stats.observe(decision, p.category_ids, cold.paths, support)
            if (
                decision.action == "suggest"
                and "coordinated_label" in decision.candidates[0].reasons
            ):
                coordinated["suggested"] += 1
                coordinated["correct"] += int(decision.candidates[0].category_id in p.category_ids)
            input_hash = fingerprint([p.source_id, p.item_id, product_features(p)])
            for mode in MODES:
                row = ProductSuggestion.model_validate_json(stream.readline(131073))
                if (
                    row.item_id != p.item_id
                    or row.binding != binding
                    or row.input_sha256 != input_hash
                    or row.mode != mode
                    or row.model_revision != summary["model_revision"]
                    or any(
                        c.path != cold.paths.get(c.category_id)
                        or c.training_support != support[c.category_id]
                        for c in row.candidates
                    )
                ):
                    raise ValueError("Invalid suggestion provenance, path or support")
                if mode == "rules" and (
                    row.action != decision.action
                    or [c.category_id for c in row.candidates]
                    != [c.category_id for c in decision.candidates]
                ):
                    raise ValueError("Rules differ between catalog and title-only inputs")
                stats[mode].observe(row, p.category_ids, cold.paths, support)
        if stream.read(1):
            raise ValueError("Extra product records")
    if summary["modes"] != {mode: metric.summary() for mode, metric in stats.items()}:
        raise ValueError("Reported metrics differ from the records")
    return {
        "verified_records": len(test) * len(MODES),
        "names_only_revision": cold.revision,
        "names_only_profile": names.snapshot.binding.profile_version,
        "title_only_actions_and_ids_match_rules": True,
        "title_only": cold_stats.summary(),
        "coordinated_label": dict(coordinated),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path)
    parser.add_argument("profiles", type=Path)
    parser.add_argument("capture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pins", type=Path, required=True)
    args = parser.parse_args()
    catalog, products = load(args.sample, args.profiles, args.pins)
    pins = json.loads(args.pins.read_bytes())["live_fixture"]["names-only"]["binding"]
    names = load_profile_bundle(
        args.profiles / "names-only", CategoryBinding.model_validate_json(json.dumps(pins))
    )
    result = verify(catalog, names, products, args.capture)
    write_json(args.output, result, private=True, initial=True)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
