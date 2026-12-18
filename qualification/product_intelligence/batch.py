"""Generate private product suggestions from JSONL files, without catalog writes."""

import argparse
import json
import os
import tempfile
from collections import Counter
from collections.abc import Iterator
from hashlib import file_digest
from pathlib import Path
from typing import Any

from scripts.build_experiment_fixture import write_json
from search_platform.category_intelligence.contracts import CategoryBinding
from search_platform.category_intelligence.profile_store import load_profile_bundle
from search_platform.category_intelligence.profiles import ProfileProduct
from search_platform.product_intelligence.suggestions import MODES, Mode, ProductSuggester


def products(path: Path) -> Iterator[ProfileProduct]:
    with path.open("rb") as stream:
        seen: set[str] = set()
        while raw := stream.readline(131073):
            if len(raw) > 131072 or len(seen) >= 50_000:
                raise ValueError("JSONL input exceeds its row or file budget")
            p = ProfileProduct.model_validate_json(raw)
            if p.item_id in seen:
                raise ValueError("Duplicate item in product file")
            seen.add(p.item_id)
            yield p
        if not seen:
            raise ValueError("Empty product file")


def run(
    bundle: Path,
    expected: CategoryBinding,
    items: Path,
    output: Path,
    *,
    training: Path | None = None,
    mode: Mode = "combined",
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError("Use a new private output directory")
    profiles = load_profile_bundle(bundle, expected)
    model = ProductSuggester(profiles, products(training) if training else ())
    counts: Counter[str] = Counter()
    output.mkdir(mode=0o700)
    destination = output / "suggestions.jsonl"
    # Publish only a complete file. Consumers must also require the final manifest.
    with tempfile.NamedTemporaryFile(dir=output, mode="w+b") as stream:
        for p in products(items):
            row = model.predict(p, expected, mode)
            counts[row.action] += 1
            stream.write(row.model_dump_json().encode() + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
        stream.seek(0)
        digest = file_digest(stream, "sha256").hexdigest()
        os.link(stream.name, destination)
    report = {
        "schema_version": "1.0",
        "binding": expected.model_dump(mode="json"),
        "model_revision": model.revision,
        "mode": mode,
        "training_items": len(model.model.training_ids),
        "items": counts.total(),
        "actions": dict(counts),
        "suggestions_sha256": digest,
    }
    write_json(output / "manifest.json", report, private=True, initial=True)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("items", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--binding", type=Path, required=True, help="Independent CategoryBinding JSON"
    )
    parser.add_argument(
        "--training", type=Path, help="Labeled ProfileProduct JSONL with disjoint item IDs"
    )
    parser.add_argument("--mode", choices=MODES, default="combined")
    args = parser.parse_args()
    binding = CategoryBinding.model_validate_json(args.binding.read_bytes())
    print(
        json.dumps(
            run(
                args.bundle,
                binding,
                args.items,
                args.output,
                training=args.training,
                mode=args.mode,
            )
        )
    )


if __name__ == "__main__":
    main()
