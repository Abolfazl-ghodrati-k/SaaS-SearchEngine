"""Small catalog-backed candidate vocabulary; candidates never activate themselves."""

import hashlib
from collections.abc import Sequence
from typing import Any

from search_platform.configuration.alias_candidate_compatibility import checker
from search_platform.configuration.query_aliases import alias_key

# Curated candidates are offered only when one spelling exists as a catalog brand.
# They remain suggestions requiring an explicit tenant publication.
BRAND_SPELLINGS = (
    ("Samsung", "سامسونگ"),
    ("Apple", "اپل"),
    ("Xiaomi", "شیائومی"),
    ("Huawei", "هواوی"),
    ("Nokia", "نوکیا"),
    ("Sony", "سونی"),
    ("Asus", "ایسوس"),
    ("LG", "ال جی"),
)


def suggest(
    brands: list[str],
    rules: list[dict[str, Any]],
    *,
    declared: Sequence[dict[str, Any]] = (),
    limit: int = 32,
) -> list[dict[str, Any]]:
    existing = {alias_key(rule["source"]) for rule in rules}
    candidates: dict[str, dict[str, Any]] = {}
    ambiguous: set[str] = set()
    compatible = checker(rules)

    def add(source: str, brand: str, kind: str, brand_id: str | None = None) -> None:
        key, target = alias_key(source), alias_key(brand)
        if key in existing or key in ambiguous:
            return
        prior = candidates.get(key)
        if prior and alias_key(prior["alternatives"][0]) != target:
            candidates.pop(key)
            ambiguous.add(key)
            return
        identity = hashlib.sha256((key + "\0" + target).encode()).hexdigest()[:16]
        candidate = {"id": "catalog_" + identity, "source": source, "alternatives": [brand]}
        if not compatible(candidate):
            return
        evidence = {
            "kind": kind,
            "item_ids": [],
            "brand_ids": sorted(
                {
                    *(prior["evidence"].get("brand_ids", []) if prior else []),
                    *([brand_id] if brand_id else []),
                }
            ),
            "note": "Catalog-supplied brand alias."
            if kind == "explicit_catalog_alias"
            else "Catalog brand spelling candidate; review before publishing.",
        }
        if prior and prior["evidence"]["kind"] == "explicit_catalog_alias":
            evidence["kind"] = "explicit_catalog_alias"
            evidence["note"] = "Catalog-supplied brand alias."
        candidates[key] = {**candidate, "evidence": evidence}

    pairs = [
        (source, record["name"], "explicit_catalog_alias", record["id"])
        for record in sorted(declared, key=lambda value: value["id"])
        for source in record["aliases"]
    ]
    for brand in sorted(set(brands)):
        for pair in BRAND_SPELLINGS:
            if alias_key(brand) not in {alias_key(value) for value in pair}:
                continue
            source = next(value for value in pair if alias_key(value) != alias_key(brand))
            pairs.append((source, brand, "catalog", None))
    # Record every equivalence claim before deciding whether it is safe to
    # publish. An invalid/code target must not hide conflicting catalog evidence.
    claims: dict[str, set[str]] = {}
    for source, brand, _, _ in pairs:
        claims.setdefault(alias_key(source), set()).add(alias_key(brand))
    ambiguous.update(source for source, targets in claims.items() if len(targets) > 1)
    for source, brand, kind, brand_id in pairs:
        add(source, brand, kind, brand_id)
    return [candidates[key] for key in sorted(candidates)][:limit]
