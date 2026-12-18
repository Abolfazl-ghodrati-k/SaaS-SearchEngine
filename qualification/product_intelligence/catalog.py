"""Read only pinned local files. No API credentials, database or index needed."""

import argparse
import hashlib
import json
from pathlib import Path

from qualification.relevance.category_evidence import direct_ids
from search_platform.category_intelligence.contracts import CategoryBinding, fingerprint
from search_platform.category_intelligence.profile_store import load_profile_bundle
from search_platform.category_intelligence.profiles import (
    LoadedCategoryProfiles,
    ProfileAttribute,
    ProfileProduct,
)


def arguments(description: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("sample", type=Path)
    parser.add_argument("profiles", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pins", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(mode=0o700, exist_ok=False)
    return args


def load(
    sample: Path, profiles: Path, pins: Path
) -> tuple[LoadedCategoryProfiles, list[ProfileProduct]]:
    fixture = json.loads(pins.read_bytes())["live_fixture"]
    expected = CategoryBinding.model_validate_json(json.dumps(fixture["catalog"]["binding"]))
    bundle = load_profile_bundle(profiles / "catalog", expected)
    raw = sample.read_bytes()
    if hashlib.sha256(raw).hexdigest() != fixture["fixture_sample_sha256"]:
        raise ValueError("Sample differs from the independent evidence")
    scope = expected.scope
    if len(scope.source_ids) != 1:
        raise ValueError("Select exactly one source")
    products = []
    digests = {}
    for row in json.loads(raw):
        attrs = tuple(
            ProfileAttribute(
                key=a["key"],
                values=tuple(a["labels"]) if a["kind"] == "categorical" else (a["text"],),
            )
            for a in row["source_attributes"]
            if a["kind"] in ("text", "categorical")
        )
        p = ProfileProduct(
            tenant_id=scope.tenant_id,
            source_id=scope.source_ids[0],
            generation_id=scope.generation_id,
            item_id=row["item_id"],
            title=row["title"],
            category_ids=tuple(direct_ids(row)),
            attributes=attrs,
        )
        if p.item_id in digests:
            raise ValueError("Duplicate sample ID")
        products.append(p)
        digests[p.item_id] = fingerprint(p.feature_document())
    if (
        fingerprint({"scope": scope.model_dump(mode="json"), "records": sorted(digests.items())})
        != bundle.artifact.corpus_sha256
    ):
        raise ValueError("Sample content and assigned categories do not match the pinned build")
    return bundle, products
