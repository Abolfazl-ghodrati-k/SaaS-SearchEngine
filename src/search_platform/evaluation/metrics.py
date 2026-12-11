"""Deterministic judged-pool scores, with explicit applicability and denominators."""

import math
from typing import Any

from search_platform.evaluation.contracts import (
    Dataset,
    Query,
    RankedQuery,
    Run,
    context_digest,
    digest,
    validate_run,
)

MetricValues = dict[str, float | None]


def score_query(query: Query, result: RankedQuery, *, depth: int = 200) -> MetricValues:
    judgments = {j.item_id: j for j in query.judgments}
    grades = {item_id: j.effective_grade for item_id, j in judgments.items()}
    relevant = {item_id for item_id, grade in grades.items() if grade >= 2}
    ideal = sorted(grades.values(), reverse=True)
    metrics: MetricValues = {}
    for cutoff in (5, 10, 20):
        numerator = math.fsum(
            (2 ** grades.get(item_id, 0) - 1) / math.log2(rank + 2)
            for rank, item_id in enumerate(result.item_ids[:cutoff])
        )
        denominator = math.fsum(
            (2**grade - 1) / math.log2(rank + 2) for rank, grade in enumerate(ideal[:cutoff])
        )
        metrics[f"ndcg@{cutoff}"] = numerator / denominator if relevant else None
    metrics["precision@10"] = sum(item_id in relevant for item_id in result.item_ids[:10]) / 10
    for cutoff in (100, 200):
        metrics[f"judged_recall@{cutoff}"] = (
            sum(item_id in relevant for item_id in result.item_ids[:cutoff]) / len(relevant)
            if relevant and cutoff <= depth
            else None
        )
    exact_rank = next(
        (rank for rank, item_id in enumerate(result.item_ids[:10], 1) if grades.get(item_id) == 3),
        None,
    )
    exact = query.intent == "exact" and bool(relevant)
    metrics["mrr@10_exact"] = (1 / exact_rank if exact_rank else 0.0) if exact else None
    metrics["hit_rate@10_exact"] = float(exact_rank is not None) if exact else None
    metrics["abstention_correct"] = (
        float(result.status == "ok" and not result.item_ids) if not relevant else None
    )
    top = result.item_ids[:10]
    metrics["unjudged_rate@10"] = sum(item_id not in judgments for item_id in top) / max(
        1, len(top)
    )
    metrics["top1_constraint_violation"] = float(
        bool(top and top[0] in judgments and judgments[top[0]].constraint_violation)
    )
    metrics["error_rate"] = float(result.status == "error")
    return metrics


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    macro: MetricValues = {}
    weighted: MetricValues = {}
    denominators: dict[str, int] = {}
    for name in rows[0]["metrics"]:
        applicable = [row for row in rows if row["metrics"][name] is not None]
        denominators[name] = len(applicable)
        macro[name] = (
            math.fsum(row["metrics"][name] for row in applicable) / len(applicable)
            if applicable
            else None
        )
        # Normalize before summing, avoiding overflow for finite but large weights.
        maximum = max((row["traffic_weight"] for row in applicable), default=1.0)
        weights = [row["traffic_weight"] / maximum for row in applicable]
        weighted[name] = (
            math.fsum(row["metrics"][name] * weight for row, weight in zip(applicable, weights))
            / math.fsum(weights)
            if applicable
            else None
        )
    return {
        "query_count": len(rows),
        "macro": macro,
        "declared_weighted": weighted,
        "denominators": denominators,
    }


def evaluate(dataset: Dataset, run: Run, *, allow_automated: bool = False) -> dict[str, Any]:
    if any(q.expected_outcome == "unreviewed" for q in dataset.queries):
        raise ValueError("cannot score a collection with unreviewed query outcomes")
    automated_judgments = sum(
        j.assessor_kind == "automated" for q in dataset.queries for j in q.judgments
    )
    automated_outcomes = sum(q.outcome_assessor_kind == "automated" for q in dataset.queries)
    if (automated_judgments or automated_outcomes) and not allow_automated:
        raise ValueError("automated assessments require explicit pilot scoring")
    if dataset.schema_version == "1.1" and dataset.origin == "approved_catalog":
        if any(j.review_status != "reviewed" for q in dataset.queries for j in q.judgments):
            raise ValueError("approved catalog scoring requires human-reviewed judgments")
    validate_run(dataset, run)
    results = {q.query_id: q for q in run.queries}
    rows: list[dict[str, Any]] = [
        {
            "query_id": query.query_id,
            "family_id": query.family_id,
            "split": query.split,
            "slices": query.slices,
            "traffic_weight": query.traffic_weight,
            "status": results[query.query_id].status,
            "metrics": score_query(query, results[query.query_id], depth=run.depth),
        }
        for query in dataset.queries
    ]
    total_labels = sum(len(q.judgments) for q in dataset.queries)
    reviewed = sum(j.review_status == "reviewed" for q in dataset.queries for j in q.judgments)
    top_count = sum(len(q.item_ids[:10]) for q in run.queries)
    unjudged = sum(
        item_id not in {j.item_id for j in query.judgments}
        for query in dataset.queries
        for item_id in results[query.query_id].item_ids[:10]
    )
    limitations = [
        "Recall is against judged pools, not absolute catalog recall.",
        "Unjudged items have zero gain for scoring; they are not human-judged irrelevant.",
        "Declared weights are collection inputs, not verified production traffic proportions.",
        "No latency, significance, production-readiness or release acceptance is established.",
        "Hard-constraint violation counts cover judged returned items only.",
    ]
    if dataset.origin == "synthetic":
        limitations.append("Synthetic collection; not representative customer relevance evidence.")
    if reviewed < total_labels:
        limitations.append("Draft judgments remain; human review is incomplete.")
    if automated_judgments or automated_outcomes:
        limitations.append("Automated assessments are included in this pilot comparison.")
    if run.result_scope == "bounded_candidates":
        limitations.append(
            "Bounded candidate page; recall cutoffs deeper than the captured page are unavailable."
        )
    return {
        "schema_version": "1.0",
        "metric_specification": "persian-commerce-relevance-1.0",
        "primary_metric": "ndcg@10",
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.version,
        "dataset_sha256": digest(dataset),
        "context_sha256": context_digest(dataset),
        "catalog_revision": dataset.catalog_revision,
        "evaluation_time": dataset.evaluation_time,
        "run_id": run.run_id,
        "run_sha256": digest(run),
        "engine": run.engine,
        "engine_revision": run.engine_revision,
        "configuration_revision": run.configuration_revision,
        "index_generation": run.index_generation,
        "depth": run.depth,
        **({"result_scope": run.result_scope} if run.result_scope == "bounded_candidates" else {}),
        "release_ready": False,
        **(
            {
                "review_provenance": {
                    "automated_judgments": automated_judgments,
                    "automated_outcomes": automated_outcomes,
                }
            }
            if automated_judgments or automated_outcomes
            else {}
        ),
        "counts": {
            "queries": len(rows),
            "failed_queries": sum(q.status == "error" for q in run.queries),
            "expected_empty_queries": sum(
                q.expected_outcome == "no_relevant" for q in dataset.queries
            ),
            "judgments": total_labels,
            "reviewed_judgments": reviewed,
            "ranked_items_at_10": top_count,
            "unjudged_items_at_10": unjudged,
            "top1_constraint_violations": sum(
                row["metrics"]["top1_constraint_violation"] == 1 for row in rows
            ),
        },
        "label_coverage_at_10": (top_count - unjudged) / top_count if top_count else None,
        "aggregate": summarize(rows),
        "slices": {
            name: summarize([row for row in rows if name in row["slices"]])
            for name in sorted({name for query in dataset.queries for name in query.slices})
        },
        "splits": {
            name: summarize([row for row in rows if row["split"] == name])
            for name in sorted({query.split for query in dataset.queries})
        },
        "queries": rows,
        "limitations": limitations,
    }


def compare(
    dataset: Dataset, baseline: Run, candidate: Run, *, allow_automated: bool = False
) -> dict[str, Any]:
    if baseline.depth != candidate.depth:
        raise ValueError("comparison runs must use the same retrieval depth")
    if baseline.result_scope != candidate.result_scope:
        raise ValueError("comparison runs must use the same result scope")
    before = evaluate(dataset, baseline, allow_automated=allow_automated)
    after = evaluate(dataset, candidate, allow_automated=allow_automated)

    def delta(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
        return {
            method: {
                name: right[method][name] - value
                if value is not None and right[method][name] is not None
                else None
                for name, value in left[method].items()
            }
            for method in ("macro", "declared_weighted")
        }

    return {
        "schema_version": "1.0",
        "baseline": before,
        "candidate": after,
        "delta": delta(before["aggregate"], after["aggregate"]),
        "slice_deltas": {
            name: delta(before["slices"][name], after["slices"][name]) for name in before["slices"]
        },
        "split_deltas": {
            name: delta(before["splits"][name], after["splits"][name]) for name in before["splits"]
        },
        "interpretation": "Candidate minus baseline; descriptive differences without significance testing.",
    }
