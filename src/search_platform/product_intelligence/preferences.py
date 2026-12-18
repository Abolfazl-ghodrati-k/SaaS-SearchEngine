"""Offline scoring over the complete eligible set, before any pagination."""

import math
from collections.abc import Iterable
from typing import Annotated, Literal

from pydantic import Field

from search_platform.category_intelligence.contracts import (
    CategoryQuery,
    Contract,
    Digest,
    Identifier,
    ResolverInput,
    fingerprint,
)
from search_platform.category_intelligence.profiles import ProfileProduct
from search_platform.category_intelligence.ranking import CategoryBoostPlan
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.product_intelligence.attributes import (
    AttributeExtractor,
    AttributeSignal,
    FieldName,
    QueryFeatures,
)

Weight = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class PreferencePolicy(Contract):
    schema_version: Literal["preferences-1"] = "preferences-1"
    color: Weight = 1.0
    size: Weight = 1.0
    brand: Weight = 1.0
    audience: Weight = 1.0
    title_factor: Weight = 0.6
    cap: Annotated[float, Field(ge=0, le=0.12, allow_inf_nan=False)] = 0.1

    def weight(self, field: FieldName) -> float:
        return {
            "color": self.color,
            "size": self.size,
            "brand": self.brand,
            "audience": self.audience,
        }[field]


class PreferencePlan(Contract):
    features: QueryFeatures
    policy: PreferencePolicy
    category: CategoryBoostPlan
    request_hash: Digest

    @property
    def version(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


class Comparison(Contract):
    wanted: AttributeSignal
    evidence: AttributeSignal | None
    outcome: Literal["match", "alternative", "unknown", "mismatch"]
    adjustment: float


class RankedProduct(Contract):
    item_id: Identifier
    category_match: bool
    base_score: float
    final_score: float
    comparisons: tuple[Comparison, ...]


def _relationship(
    wanted: AttributeSignal, actual: AttributeSignal | None
) -> Literal["match", "alternative", "unknown", "mismatch"]:
    if not actual:
        return "unknown"
    value = wanted.values[0]
    if value in actual.values:
        return "match"
    if wanted.field == "color" and any(
        {value, v} in ({"navy", "blue"}, {"burgundy", "red"}) for v in actual.values
    ):
        return "alternative"
    if wanted.field == "audience":
        if any(
            {value, v} <= {"boys", "girls", "kids"}
            and "kids" in {value, v}
            or {value, v} <= {"men", "women", "unisex"}
            and "unisex" in {value, v}
            for v in actual.values
        ):
            return "alternative"
    if wanted.field == "size" and any(v[0].isdigit() != value[0].isdigit() for v in actual.values):
        return "unknown"
    return "mismatch"


def compare(
    features: QueryFeatures, signals: tuple[AttributeSignal, ...], policy: PreferencePolicy
) -> tuple[Comparison, ...]:
    observed = {s.field: s for s in signals}
    total = sum(policy.weight(w.field) for w in features.signals)
    result = []
    for wanted in features.signals:
        evidence = observed.get(wanted.field)
        outcome = _relationship(wanted, evidence)
        coefficient = {"match": 1.0, "alternative": 0.25, "unknown": 0.0, "mismatch": -0.5}[outcome]
        if evidence and evidence.origin == "title":
            coefficient *= policy.title_factor
        share = policy.weight(wanted.field) / total if total else 0.0
        result.append(
            Comparison(
                wanted=wanted,
                evidence=evidence,
                outcome=outcome,
                adjustment=policy.cap * share * coefficient,
            )
        )
    return tuple(result)


def prepare(
    extractor: AttributeExtractor,
    request: ContextualFirst,
    category: CategoryBoostPlan | None,
    policy: PreferencePolicy = PreferencePolicy(),
) -> PreferencePlan | None:
    """Require the original, caller-accepted V2 category decision for this exact query."""
    if (
        category is None
        or category.schema_version != "category-priority-1"
        or request.sort is not None
        or request.grouping != "none"
        or request.text_mode != "any_words"
        or request.protected_identifiers
        or request.category_scopes
        or policy.cap == 0
    ):
        return None
    snapshot = extractor.snapshot
    expected = ResolverInput(binding=snapshot.binding, query=CategoryQuery(text=request.q))
    if category.binding != snapshot.binding or category.input_sha256 != expected.input_sha256:
        raise ValueError("Category plan does not match the query and catalog")
    nodes = snapshot.taxonomy.by_id
    if any(c not in nodes for c in category.category_ids):
        raise ValueError("Unknown category target")
    paths = {n for c in category.category_ids for n in snapshot.taxonomy.path(c)}
    if {p.category_id for p in category.proofs} != paths or any(
        p.incarnation != nodes[p.category_id].incarnation
        or p.head_revision != nodes[p.category_id].head_revision
        for p in category.proofs
    ):
        raise ValueError("Stale or incomplete category proofs")
    features = extractor.query(request.q)
    if features.bypass or not any(policy.weight(w.field) for w in features.signals):
        return None
    return PreferencePlan(
        features=features,
        policy=policy,
        category=category,
        request_hash=fingerprint(request.model_dump(mode="json")),
    )


def rank(
    extractor: AttributeExtractor,
    request: ContextualFirst,
    plan: PreferencePlan,
    eligible: Iterable[tuple[ProfileProduct, float]],
) -> tuple[RankedProduct, ...]:
    """Accept raw lexical scores only. Caller retains eligibility and explicit filters."""
    if prepare(extractor, request, plan.category, plan.policy) != plan:
        raise ValueError("Preference inputs changed")
    targets = set(plan.category.category_ids)
    taxonomy = extractor.snapshot.taxonomy
    seen: set[str] = set()
    rows = []
    for product, score in eligible:
        if product.item_id in seen or len(seen) >= 50_000 or score < 0 or not math.isfinite(score):
            raise ValueError("Duplicate, oversized or invalid lexical result set")
        seen.add(product.item_id)
        signals = extractor.product(product)
        member = any(targets.intersection(taxonomy.path(i)) for i in product.category_ids)
        base = (1.0 if member else 0.0) + 0.5 * score / (1.0 + score)
        evidence = compare(plan.features, signals, plan.policy) if member else ()
        rows.append(
            RankedProduct(
                item_id=product.item_id,
                category_match=member,
                base_score=base,
                final_score=base + math.fsum(e.adjustment for e in evidence),
                comparisons=evidence,
            )
        )
    return tuple(sorted(rows, key=lambda row: (-row.final_score, row.item_id)))
