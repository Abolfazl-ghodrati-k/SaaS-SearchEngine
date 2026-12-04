"""Bounded paired NDCG uncertainty with whole-family, fixed-stratum resampling.

This is an offline characterization, never a release or non-inferiority decision.
The plan and assessor rubric must be frozen before inspecting either ranking.
"""

import math
import random
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from search_platform.evaluation.contracts import Dataset, Run, digest
from search_platform.evaluation.metrics import evaluate, score_query

MIN_RESAMPLES = 100
MAX_RESAMPLES = 10000
MAX_QUERIES = 10000
MAX_CRITICAL_SLICES = 32
MAX_CLUSTER_DRAWS = 5000000


@dataclass(frozen=True)
class _Pair:
    query_id: str
    family_id: str
    stratum: str
    slices: frozenset[str]
    weight: float
    difference: float


def _normalized(values: Mapping[str, float]) -> dict[str, float]:
    if not values or any(not math.isfinite(value) or value <= 0 for value in values.values()):
        raise ValueError("Declared weight range exceeds numeric precision")
    maximum = max(values.values())
    scaled = {key: value / maximum for key, value in values.items()}
    if any(value == 0 for value in scaled.values()):
        raise ValueError("Declared weight range exceeds numeric precision")
    total = math.fsum(scaled.values())
    normalized = {key: value / total for key, value in scaled.items()}
    if any(value == 0 for value in normalized.values()):
        raise ValueError("Declared weight range exceeds numeric precision")
    return normalized


def _percentile(sorted_values: list[float], fraction: float) -> float:
    position = (len(sorted_values) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * (position - lower)


def _interval(
    pairs: list[_Pair],
    *,
    all_stratum_mass: Mapping[str, float],
    fixed_stratum_mass: Mapping[str, float],
    resamples: int,
    seed: int,
    confidence: float,
    label: str,
) -> dict[str, Any]:
    if not pairs:
        return {
            "query_count": 0,
            "family_count": 0,
            "estimate": None,
            "lower": None,
            "upper": None,
            "strata": {},
            "limitations": ["No queries with known relevant judgments in this cell."],
        }

    grouped: dict[str, dict[str, list[_Pair]]] = defaultdict(lambda: defaultdict(list))
    for pair in pairs:
        grouped[pair.stratum][pair.family_id].append(pair)
    # Within a critical slice, condition the predeclared stratum mass on its
    # frozen weighted membership. Draws never change these resulting masses.
    subset_mass = {
        name: math.fsum(pair.weight for family in families.values() for pair in family)
        for name, families in grouped.items()
    }
    masses = _normalized(
        {
            name: fixed_stratum_mass[name] * (mass / all_stratum_mass[name])
            for name, mass in subset_mass.items()
        }
    )
    clusters: dict[str, list[tuple[float, float]]] = {}
    strata: dict[str, dict[str, Any]] = {}
    limitations = []
    for name, families in sorted(grouped.items()):
        clusters[name] = [
            (
                math.fsum(pair.weight * pair.difference for pair in members),
                math.fsum(pair.weight for pair in members),
            )
            for _, members in sorted(families.items())
        ]
        if len(families) == 1:
            limitations.append(
                f"Stratum {name} has one family; its bootstrap cannot estimate between-family variation."
            )
        strata[name] = {
            "family_count": len(families),
            "query_count": sum(len(members) for members in families.values()),
            "fixed_mass": masses[name],
        }
    estimate = math.fsum(
        masses[name]
        * (
            math.fsum(numerator for numerator, _ in values)
            / math.fsum(denominator for _, denominator in values)
        )
        for name, values in clusters.items()
    )
    # A cell's seed is independent of other requested cells and input order.
    generator = random.Random(f"pilot.ndcg-bootstrap.v1:{seed}:{label}")
    sampled = []
    for _ in range(resamples):
        contributions = []
        for name, values in clusters.items():
            selected = [values[generator.randrange(len(values))] for _ in values]
            contributions.append(
                masses[name]
                * (
                    math.fsum(numerator for numerator, _ in selected)
                    / math.fsum(denominator for _, denominator in selected)
                )
            )
        sampled.append(math.fsum(contributions))
    sampled.sort()
    tail = (1 - confidence) / 2
    return {
        "query_count": len(pairs),
        "family_count": sum(len(values) for values in clusters.values()),
        "estimate": estimate,
        "lower": _percentile(sampled, tail),
        "upper": _percentile(sampled, 1 - tail),
        "strata": strata,
        "limitations": limitations,
    }


def paired_uncertainty(
    dataset: Dataset,
    baseline: Run,
    candidate: Run,
    *,
    critical_slices: Sequence[str] = (),
    resamples: int = 2000,
    seed: int = 0,
    confidence: float = 0.95,
    stratum_weights: Mapping[str, float] | None = None,
    allow_automated: bool = False,
) -> dict[str, Any]:
    """Return paired percentile intervals for declared-weight NDCG@10 deltas.

    ``dataset.split`` supplies the dev/test strata; the Dataset contract keeps a
    family in one split. Resample whole query families uniformly within each
    split and retain their original per-query weights. Combine split estimates
    using masses frozen from the original applicable query weights, or an
    explicit positive weight for every dataset split. Explicit masses describe
    the NDCG-applicable population, not a measured production traffic mix.

    A critical-slice interval conditions those fixed masses on its original
    weighted membership. No-relevant queries belong to the separate abstention
    scorecard and are excluded from NDCG, including failures on that set.
    A failed search on a relevant query contributes zero NDCG via the existing
    scorer. Intervals express between-family sampling variation conditional on
    the given judgments; they do not measure assessor or catalog uncertainty.
    """
    if (
        isinstance(resamples, bool)
        or not isinstance(resamples, int)
        or not MIN_RESAMPLES <= resamples <= MAX_RESAMPLES
    ):
        raise ValueError(f"Bootstrap resamples must be {MIN_RESAMPLES}..{MAX_RESAMPLES}")
    if isinstance(seed, bool) or not isinstance(seed, int) or not -(2**63) <= seed < 2**63:
        raise ValueError("Bootstrap seed must be a signed 64-bit integer")
    if isinstance(confidence, bool) or not math.isfinite(confidence) or not 0.5 <= confidence < 1:
        raise ValueError("Confidence must be finite and in [0.5, 1)")
    if len(dataset.queries) > MAX_QUERIES:
        raise ValueError(f"Uncertainty calculation supports at most {MAX_QUERIES} queries")
    if isinstance(critical_slices, str):
        raise ValueError("Critical slices must be a sequence of slice identifiers")
    slices = list(critical_slices)
    known_slices = {name for query in dataset.queries for name in query.slices}
    if (
        len(slices) > MAX_CRITICAL_SLICES
        or len(set(slices)) != len(slices)
        or any(name not in known_slices for name in slices)
    ):
        raise ValueError("Critical slices must be unique known dataset slices (maximum 32)")
    if baseline.depth != candidate.depth:
        raise ValueError("Paired uncertainty requires identical retrieval depths")
    if dataset.origin == "approved_catalog" and (
        any(query.outcome_assessor_kind != "human" for query in dataset.queries)
        or any(
            judgment.review_status != "reviewed" or judgment.assessor_kind != "human"
            for query in dataset.queries
            for judgment in query.judgments
        )
    ):
        raise ValueError(
            "Real-catalog uncertainty requires explicitly reviewed human judgments and outcomes"
        )
    # Reuse existing validation, provenance gates and error denominators.
    before = evaluate(dataset, baseline, allow_automated=allow_automated)
    after = evaluate(dataset, candidate, allow_automated=allow_automated)
    results_before = {query.query_id: query for query in baseline.queries}
    results_after = {query.query_id: query for query in candidate.queries}
    maximum_weight = max(
        (query.traffic_weight for query in dataset.queries if query.expected_outcome == "relevant"),
        default=1.0,
    )
    pairs = []
    for query in sorted(dataset.queries, key=lambda item: item.query_id):
        left = score_query(query, results_before[query.query_id])["ndcg@10"]
        right = score_query(query, results_after[query.query_id])["ndcg@10"]
        if left is None or right is None:
            continue
        weight = query.traffic_weight / maximum_weight
        if weight == 0:
            raise ValueError("Declared query weight range exceeds numeric precision")
        pairs.append(
            _Pair(
                query_id=query.query_id,
                family_id=query.family_id,
                stratum=query.split,
                slices=frozenset(query.slices),
                weight=weight,
                difference=right - left,
            )
        )

    splits = {query.split for query in dataset.queries}
    declared = None
    if stratum_weights is not None:
        if set(stratum_weights) != splits or any(
            isinstance(value, bool) or not math.isfinite(value) or value <= 0
            for value in stratum_weights.values()
        ):
            raise ValueError(
                "Stratum weights must be finite positive values for every dataset split"
            )
        declared = _normalized(stratum_weights)
    all_mass: dict[str, float] = {
        name: math.fsum(pair.weight for pair in pairs if pair.stratum == name)
        for name in sorted(splits)
    }
    fixed_mass: dict[str, float] = (
        {name: declared[name] for name, mass in all_mass.items() if mass > 0}
        if declared is not None
        else {name: mass for name, mass in all_mass.items() if mass > 0}
    )
    cells = {"overall": pairs} | {
        "slice:" + name: [pair for pair in pairs if name in pair.slices] for name in sorted(slices)
    }
    draws = resamples * sum(
        len({(pair.stratum, pair.family_id) for pair in members}) for members in cells.values()
    )
    if draws > MAX_CLUSTER_DRAWS:
        raise ValueError("Uncertainty calculation exceeds its bounded family-resampling budget")
    intervals = {
        name: _interval(
            members,
            all_stratum_mass=all_mass,
            fixed_stratum_mass=fixed_mass,
            resamples=resamples,
            seed=seed,
            confidence=confidence,
            label=name,
        )
        for name, members in cells.items()
    }
    limitations = [
        "Conditional on the supplied judged pools, fixed query weights and frozen plan.",
        "Fixed dev/test split masses are declared inputs, not verified production traffic proportions.",
        "Percentile intervals do not include assessor disagreement, catalog drift or unseen query families.",
        "Critical-slice intervals are marginal; no multiple-comparison adjustment or release decision is supplied.",
        "No-relevant queries are excluded from NDCG and remain in the separate abstention scorecard.",
    ]
    if dataset.origin == "synthetic":
        limitations.append("Synthetic collection; intervals are engineering characterization only.")
    if any(j.review_status != "reviewed" for q in dataset.queries for j in q.judgments):
        limitations.append("Draft labels remain; relevance acceptance requires human review.")
    if any(mass == 0 for mass in all_mass.values()):
        limitations.append(
            "Strata without NDCG-applicable queries are excluded and masses conditioned."
        )
    if allow_automated and (
        any(q.outcome_assessor_kind == "automated" for q in dataset.queries)
        or any(j.assessor_kind == "automated" for q in dataset.queries for j in q.judgments)
    ):
        limitations.append("Automated synthetic assessments are included by explicit request.")
    return {
        "schema_version": "pilot.uncertainty.v1",
        "metric": "ndcg@10",
        "difference": "candidate_minus_baseline",
        "method": "paired_percentile_bootstrap_by_family_with_fixed_split_mass",
        "dataset_sha256": digest(dataset),
        "baseline_sha256": digest(baseline),
        "candidate_sha256": digest(candidate),
        "resamples": resamples,
        "seed": seed,
        "confidence": confidence,
        "stratum_definition": "dataset.split",
        "stratum_weights": _normalized(fixed_mass) if fixed_mass else {},
        "weight_source": "explicit_plan" if declared is not None else "declared_query_weights",
        "query_count": len(dataset.queries),
        "ndcg_applicable_queries": len(pairs),
        "excluded_no_relevant_queries": len(dataset.queries) - len(pairs),
        "baseline_failed_queries": before["counts"]["failed_queries"],
        "candidate_failed_queries": after["counts"]["failed_queries"],
        "label_coverage_at_10": {
            "baseline": before["label_coverage_at_10"],
            "candidate": after["label_coverage_at_10"],
        },
        "overall": intervals["overall"],
        "critical_slices": {name: intervals["slice:" + name] for name in sorted(slices)},
        "release_ready": False,
        "limitations": limitations,
    }
