"""Comparison, regression extraction, metric-divergence mining, and CLI workflow."""

from __future__ import annotations

from typing import Any

from qualification.relevance.p5_evaluation.contracts import (
    BlindPageJudgment,
    CapturedSearchRun,
    FrozenDataset,
    ItemRelevanceJudgment,
    PredictorOutput,
    UnblindKeyMap,
)
from qualification.relevance.p5_evaluation.metrics import (
    compute_full_evaluation,
    unblind_judgments,
)


def extract_diagnostics(
    dataset: FrozenDataset,
    runs_a: dict[str, CapturedSearchRun],
    runs_b: dict[str, CapturedSearchRun],
    predictions: dict[str, PredictorOutput],
    key_map: UnblindKeyMap,
    item_judgments: list[ItemRelevanceJudgment],
    page_judgments: list[BlindPageJudgment],
) -> dict[str, Any]:
    """Produce regression/improvement cases, metric disagreements, and human-review queue."""
    metrics_report = compute_full_evaluation(
        dataset, runs_a, runs_b, predictions, key_map, item_judgments, page_judgments
    )
    judgments_by_q, pages_by_q = unblind_judgments(key_map, item_judgments, page_judgments)

    rows = list(metrics_report["per_query"])

    def _delta_ndcg(row: dict[str, Any]) -> float:
        na = row["A"]["strict"]["ndcg@10"]
        nb = row["B"]["strict"]["ndcg@10"]
        return round((nb - na) if (na is not None and nb is not None) else 0.0, 5)

    def _delta_page(row: dict[str, Any]) -> float:
        return round(float(row["B_overall_page"]) - float(row["A_overall_page"]), 4)

    enriched: list[dict[str, Any]] = []
    for row in rows:
        qid = row["query_id"]
        d_ndcg = _delta_ndcg(row)
        d_p3 = round(row["B"]["strict"]["p@3"] - row["A"]["strict"]["p@3"], 5)
        d_p10 = round(row["B"]["strict"]["p@10"] - row["A"]["strict"]["p@10"], 5)
        d_page = _delta_page(row)
        q_item_judgs = list(judgments_by_q.get(qid, {}).values())
        uncertain_items = [j for j in q_item_judgs if j.uncertain]
        page_uncertain = bool(pages_by_q[qid]["uncertain"])

        def _top_preview(run: CapturedSearchRun) -> list[dict[str, Any]]:
            q_map = judgments_by_q.get(qid, {})
            out = []
            for item in run.items[:10]:
                j = q_map.get(item.item_id)
                out.append(
                    {
                        "rank": item.rank,
                        "item_id": item.item_id,
                        "title": item.title,
                        "category": item.category_paths[0] if item.category_paths else None,
                        "grade": j.grade if j else None,
                        "explanation": j.explanation if j else None,
                    }
                )
            return out

        enriched.append(
            {
                "query_id": qid,
                "text": row["text"],
                "split": row["split"],
                "scenario": row["scenario"],
                "department": row["department"],
                "change": row["change"],
                "delta_ndcg@10_strict": d_ndcg,
                "delta_p@3_strict": d_p3,
                "delta_p@10_strict": d_p10,
                "delta_page_overall": d_page,
                "page_preference": row["page_preference"],
                "page_rationale": pages_by_q[qid]["rationale"],
                "expected_intent": dataset.expected_intents[qid].model_dump(mode="json"),
                "prediction": predictions[qid].model_dump(mode="json"),
                "top10_A": _top_preview(runs_a[qid]),
                "top10_B": _top_preview(runs_b[qid]),
                "uncertain_item_count": len(uncertain_items),
                "page_uncertain": page_uncertain,
            }
        )

    best_improvements = sorted(
        (r for r in enriched if r["change"] == "improved" or r["delta_ndcg@10_strict"] > 0),
        key=lambda r: r["delta_ndcg@10_strict"] + 0.1 * r["delta_page_overall"],
        reverse=True,
    )[:25]
    worst_regressions = sorted(
        (
            r
            for r in enriched
            if r["change"] in ("serious_regression", "worse") or r["delta_ndcg@10_strict"] < 0
        ),
        key=lambda r: r["delta_ndcg@10_strict"] + 0.1 * r["delta_page_overall"],
    )[:25]

    per_q_by_id = {x["query_id"]: x for x in metrics_report["per_query"]}
    disagreements = {
        "precision_up_experience_worse": [
            r
            for r in enriched
            if (r["delta_p@10_strict"] > 0.05 or r["delta_ndcg@10_strict"] > 0.05)
            and (r["delta_page_overall"] <= -0.5 or r["page_preference"] == "A_better")
        ],
        "precision_down_experience_better": [
            r
            for r in enriched
            if (r["delta_p@10_strict"] < -0.05 or r["delta_ndcg@10_strict"] < -0.05)
            and (r["delta_page_overall"] >= 0.5 or r["page_preference"] == "B_better")
        ],
        "category_right_ranking_poor": [
            r
            for r in enriched
            if predictions[r["query_id"]].ranking_boost_applied
            and per_q_by_id[r["query_id"]]["prediction"]["family_hit"]
            and (
                r["delta_page_overall"] <= 0.0
                and any(it["grade"] in (0, 1) for it in r["top10_B"][:5])
            )
        ],
        "category_wrong_lexical_rescued": [
            r
            for r in enriched
            if predictions[r["query_id"]].status == "predicted"
            and not per_q_by_id[r["query_id"]]["prediction"]["family_hit"]
            and any(it["grade"] in (3, 4) for it in r["top10_A"][:5])
        ],
    }

    review_queue = sorted(
        (
            {
                "query_id": r["query_id"],
                "text": r["text"],
                "split": r["split"],
                "scenario": r["scenario"],
                "department": r["department"],
                "priority_score": round(
                    (
                        2
                        if r["change"] == "serious_regression"
                        else 1
                        if r["change"] == "worse"
                        else 0
                    )
                    + (1.5 if r["page_uncertain"] else 0.0)
                    + 0.5 * r["uncertain_item_count"]
                    + abs(r["delta_ndcg@10_strict"])
                    + 0.2 * abs(r["delta_page_overall"]),
                    3,
                ),
                "reasons": [
                    name
                    for name, cond in (
                        ("serious_regression", r["change"] == "serious_regression"),
                        ("page_uncertain", r["page_uncertain"]),
                        ("uncertain_items", r["uncertain_item_count"] > 0),
                        (
                            "metric_vs_page_disagreement",
                            r["query_id"]
                            in {x["query_id"] for xs in disagreements.values() for x in xs},
                        ),
                    )
                    if cond
                ],
                "uncertain_item_count": r["uncertain_item_count"],
                "page_uncertain": r["page_uncertain"],
                "change": r["change"],
                "delta_ndcg@10_strict": r["delta_ndcg@10_strict"],
                "delta_page_overall": r["delta_page_overall"],
            }
            for r in enriched
            if r["page_uncertain"]
            or r["uncertain_item_count"] > 0
            or r["change"] == "serious_regression"
        ),
        key=lambda x: x["priority_score"],
        reverse=True,
    )[:30]

    return {
        "metrics": metrics_report,
        "best_improvements": best_improvements,
        "worst_regressions": worst_regressions,
        "metric_vs_judgment_disagreements": disagreements,
        "prioritized_human_review_queue": review_queue,
    }
