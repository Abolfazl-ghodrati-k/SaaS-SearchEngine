"""Quantitative IR, category-prediction, latency, and blind-preference metrics."""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import Any

from qualification.relevance.p5_evaluation.contracts import (
    BlindPageJudgment,
    CapturedSearchRun,
    ExpectedIntent,
    FrozenDataset,
    ItemRelevanceJudgment,
    PredictorOutput,
    UnblindKeyMap,
)

PAGE_DIMENSIONS = (
    "understanding_of_intent",
    "product_relevance",
    "attribute_satisfaction",
    "ranking_quality",
    "top3_quality",
    "useful_variety",
    "absence_of_distractors",
    "overall_satisfaction",
)


def percentile(sorted_values: list[float], pct: float) -> float | None:
    """Compute linear-interpolated percentile on sorted values."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(sorted_values[0], 4)
    idx = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return round(sorted_values[lo], 4)
    frac = idx - lo
    val = sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac
    return round(val, 4)


def latency_summary(runs: dict[str, CapturedSearchRun]) -> dict[str, Any]:
    """Compute latency distribution and error rate across a set of runs."""
    vals = sorted(r.elapsed_ms for r in runs.values())
    errors = sum(1 for r in runs.values() if r.error or r.status_code >= 400)
    zero_results = sum(1 for r in runs.values() if r.item_total == 0)
    return {
        "n": len(runs),
        "avg_ms": round(sum(vals) / len(vals), 4) if vals else None,
        "p50_ms": percentile(vals, 50.0),
        "p95_ms": percentile(vals, 95.0),
        "p99_ms": percentile(vals, 99.0),
        "error_count": errors,
        "error_rate": errors / len(runs) if runs else None,
        "zero_result_count": zero_results,
        "zero_result_rate": zero_results / len(runs) if runs else None,
    }


def _dcg(grades: Sequence[int], k: int) -> float:
    return float(
        sum(((2**g) - 1) / math.log2(idx + 1) for idx, g in enumerate(grades[:k], start=1))
    )


def unblind_judgments(
    key_map: UnblindKeyMap,
    item_judgments: list[ItemRelevanceJudgment],
    page_judgments: list[BlindPageJudgment],
) -> tuple[dict[str, dict[str, ItemRelevanceJudgment]], dict[str, dict[str, Any]]]:
    """Map anonymous blind item IDs and Page X/Y labels back to canonical items and Config A/B."""
    anon_to_item: dict[tuple[str, str], str] = {}
    for qid, mappings in key_map.items_by_query.items():
        for m in mappings:
            anon_to_item[(qid, m.anon_item_id)] = m.item_id

    by_query_items: dict[str, dict[str, ItemRelevanceJudgment]] = defaultdict(dict)
    for j in item_judgments:
        key = (j.query_id, j.anon_item_id)
        if key not in anon_to_item:
            raise ValueError(f"Unknown blind item key {key}")
        item_id = anon_to_item[key]
        if item_id in by_query_items[j.query_id]:
            raise ValueError(f"Duplicate item judgment for {(j.query_id, item_id)}")
        by_query_items[j.query_id][item_id] = j

    expected_item_pairs = set(anon_to_item)
    observed_item_pairs = {(j.query_id, j.anon_item_id) for j in item_judgments}
    missing_items = expected_item_pairs - observed_item_pairs
    if missing_items:
        raise ValueError(
            f"Missing {len(missing_items)} pooled item judgments before unblinding "
            f"(first 3: {sorted(missing_items)[:3]})"
        )

    by_query_pages: dict[str, dict[str, Any]] = {}
    for pj in page_judgments:
        mapping = key_map.pages_by_query.get(pj.query_id)
        if mapping is None:
            raise ValueError(f"Unknown page judgment query_id={pj.query_id}")
        if pj.query_id in by_query_pages:
            raise ValueError(f"Duplicate page judgment query_id={pj.query_id}")
        if mapping.page_x_config == "A_lexical":
            scores_a = pj.page_x_scores
            scores_b = pj.page_y_scores
            pref_map = {"X_better": "A_better", "Y_better": "B_better"}
        else:
            scores_a = pj.page_y_scores
            scores_b = pj.page_x_scores
            pref_map = {"X_better": "B_better", "Y_better": "A_better"}
        by_query_pages[pj.query_id] = {
            "A_lexical": scores_a,
            "B_category": scores_b,
            "preference": pref_map.get(pj.preference, pj.preference),
            "rationale": pj.rationale,
            "uncertain": pj.uncertain,
            "uncertainty_reason": pj.uncertainty_reason,
            "assessor_kind": pj.assessor_kind,
            "review_status": pj.review_status,
        }

    missing_pages = set(key_map.pages_by_query) - set(by_query_pages)
    if missing_pages:
        raise ValueError(f"Missing {len(missing_pages)} blind page judgments before unblinding")
    return dict(by_query_items), by_query_pages


def score_single_query_run(
    run: CapturedSearchRun,
    pool_judgments: dict[str, ItemRelevanceJudgment],
    intent: ExpectedIntent,
    *,
    top_k: int = 10,
) -> dict[str, Any]:
    """Compute per-query strict (>=3) and inclusive (>=2) IR metrics for top-10 results."""
    top_items = run.items[:top_k]
    judged: list[ItemRelevanceJudgment | None] = [
        pool_judgments.get(it.item_id) for it in top_items
    ]
    unjudged_top10 = sum(1 for it in top_items if it.item_id not in pool_judgments)
    grades_top10 = [j.grade if j is not None else 0 for j in judged]
    # Pad missing positions to fixed k ONLY for fixed cutoff Precision@k, never for micro irrelevant rate.
    strict_flags = [1 if (j is not None and j.grade >= 3) else 0 for j in judged]
    incl_flags = [1 if (j is not None and j.grade >= 2) else 0 for j in judged]

    ideal_grades = sorted((j.grade for j in pool_judgments.values()), reverse=True)
    idcg_5 = _dcg(ideal_grades, 5)
    idcg_10 = _dcg(ideal_grades, 10)
    ndcg_5 = (_dcg(grades_top10, 5) / idcg_5) if idcg_5 > 0.0 else None
    ndcg_10 = (_dcg(grades_top10, 10) / idcg_10) if idcg_10 > 0.0 else None

    first_strict = next((idx for idx, flag in enumerate(strict_flags, start=1) if flag), None)
    first_incl = next((idx for idx, flag in enumerate(incl_flags, start=1) if flag), None)

    returned_n = len(top_items)
    irr_count = sum(1 for j in judged if j is not None and j.grade == 0)
    type_match_count = sum(1 for j in judged if j is not None and j.primary_type_match)
    type_match_top3 = sum(1 for j in judged[:3] if j is not None and j.primary_type_match)
    type_match_top1 = (
        1 if (judged and judged[0] is not None and judged[0].primary_type_match) else 0
    )

    in_catalog = intent.expected_in_catalog in ("present", "rare") and not intent.should_abstain
    return {
        "query_id": run.query_id,
        "returned_top10": returned_n,
        "item_total": run.item_total,
        "zero_result": float(run.item_total == 0),
        "unjudged_top10": unjudged_top10,
        "strict": {
            "p@1": float(strict_flags[0]) if strict_flags else 0.0,
            "p@3": sum(strict_flags[:3]) / 3.0,
            "p@5": sum(strict_flags[:5]) / 5.0,
            "p@10": sum(strict_flags[:10]) / 10.0,
            "mrr@10": (1.0 / first_strict) if first_strict else 0.0,
            "ndcg@5": ndcg_5,
            "ndcg@10": ndcg_10,
        },
        "inclusive": {
            "p@1": float(incl_flags[0]) if incl_flags else 0.0,
            "p@3": sum(incl_flags[:3]) / 3.0,
            "p@5": sum(incl_flags[:5]) / 5.0,
            "p@10": sum(incl_flags[:10]) / 10.0,
            "mrr@10": (1.0 / first_incl) if first_incl else 0.0,
            "ndcg@5": ndcg_5,
            "ndcg@10": ndcg_10,
        },
        "irrelevant_count_top10": irr_count,
        "irrelevant_rate_macro": (irr_count / returned_n) if returned_n > 0 else None,
        "irrelevant_slot_fraction": irr_count / 10.0,
        "primary_type_acc@1": (
            float(type_match_top1)
            if (in_catalog and returned_n > 0)
            else (0.0 if in_catalog else None)
        ),
        "primary_type_acc@3": (
            type_match_top3 / min(3, returned_n)
            if (in_catalog and returned_n > 0)
            else (0.0 if in_catalog else None)
        ),
        "primary_type_acc@10": (
            type_match_count / returned_n
            if (in_catalog and returned_n > 0)
            else (0.0 if in_catalog else None)
        ),
    }


def _bootstrap_ci(
    deltas: list[float],
    *,
    n_boot: int = 2000,
    seed: int = 20261212,
) -> tuple[float | None, float | None, float | None]:
    if not deltas:
        return None, None, None
    mean_val = sum(deltas) / len(deltas)
    if len(deltas) == 1:
        return mean_val, mean_val, mean_val
    rng = random.Random(seed)
    n = len(deltas)
    samples: list[float] = []
    for _ in range(n_boot):
        s = sum(deltas[rng.randrange(n)] for _ in range(n)) / n
        samples.append(s)
    samples.sort()
    lo = samples[int(0.025 * (n_boot - 1))]
    hi = samples[int(0.975 * (n_boot - 1))]
    return round(mean_val, 5), round(lo, 5), round(hi, 5)


def score_category_predictions(
    dataset: FrozenDataset,
    predictions: dict[str, PredictorOutput],
) -> dict[str, Any]:
    """Evaluate PersianCategoryResolver decisions against frozen ExpectedIntents."""
    total = len(dataset.queries)
    non_abstain_intents = [
        q for q in dataset.queries if not dataset.expected_intents[q.query_id].should_abstain
    ]
    abstain_intents = [
        q for q in dataset.queries if dataset.expected_intents[q.query_id].should_abstain
    ]
    predicted_all = [q for q in dataset.queries if predictions[q.query_id].status == "predicted"]

    exact_hits = 0
    family_hits = 0
    incorrect_pred_total = 0
    incorrect_on_non_abstain = 0
    false_pred_on_abstain = 0
    false_abstentions = 0
    appropriate_abstentions = 0
    confident_predictions = 0
    confident_errors = 0
    per_query: dict[str, dict[str, Any]] = {}

    for query in dataset.queries:
        qid = query.query_id
        intent = dataset.expected_intents[qid]
        pred = predictions[qid]
        pred_ids = set(pred.predicted_category_ids)
        acc_ids = set(intent.acceptable_category_ids)
        fam_ids = set(intent.acceptable_category_family) | acc_ids
        is_pred = pred.status == "predicted"
        # Ranking boost is applied ONLY when _confident(prediction) holds in CategoryRankingService.
        is_confident = pred.ranking_boost_applied or (
            is_pred
            and (
                (pred.heuristic_strength in ("high", "medium"))
                or (pred.probability is not None and pred.probability >= 0.70)
            )
        )
        exact_hit = bool(is_pred and (pred_ids & acc_ids))
        family_hit = bool(is_pred and (pred_ids & fam_ids))

        if intent.should_abstain:
            if not is_pred:
                appropriate_abstentions += 1
                outcome = (
                    "correct_ambiguous_abstain"
                    if pred.status == "ambiguous"
                    else "correct_abstention"
                )
            else:
                false_pred_on_abstain += 1
                incorrect_pred_total += 1
                if is_confident:
                    confident_predictions += 1
                    confident_errors += 1
                outcome = "should_have_abstained"
        else:
            if not is_pred:
                false_abstentions += 1
                outcome = (
                    "false_ambiguous_abstain" if pred.status == "ambiguous" else "false_abstention"
                )
            else:
                if is_confident:
                    confident_predictions += 1
                if exact_hit:
                    exact_hits += 1
                if family_hit:
                    family_hits += 1
                    outcome = "exact_hit" if exact_hit else "family_hit"
                else:
                    incorrect_pred_total += 1
                    incorrect_on_non_abstain += 1
                    if is_confident:
                        confident_errors += 1
                    outcome = "wrong_category"

        per_query[qid] = {
            "status": pred.status,
            "reason": pred.reason,
            "ranking_boost_applied": pred.ranking_boost_applied,
            "heuristic_strength": pred.heuristic_strength,
            "probability": pred.probability,
            "should_abstain": intent.should_abstain,
            "exact_hit": exact_hit,
            "family_hit": family_hit,
            "outcome": outcome,
        }

    n_pred = len(predicted_all)
    n_should_pred = len(non_abstain_intents)
    n_should_abstain = len(abstain_intents)
    n_pred_on_non_abstain = sum(
        1 for q in non_abstain_intents if predictions[q.query_id].status == "predicted"
    )
    return {
        "denominators": {
            "total_queries": total,
            "predicted_queries": n_pred,
            "should_predict_queries": n_should_pred,
            "predicted_when_should_predict": n_pred_on_non_abstain,
            "should_abstain_queries": n_should_abstain,
            "confident_predictions": confident_predictions,
        },
        "coverage_overall": n_pred / total if total else None,
        "coverage_on_should_predict": n_pred_on_non_abstain / n_should_pred
        if n_should_pred
        else None,
        "category_precision_exact_all_predicted": exact_hits / n_pred if n_pred else None,
        "category_precision_family_all_predicted": family_hits / n_pred if n_pred else None,
        "category_precision_exact_on_should_predict": (
            exact_hits / n_pred_on_non_abstain if n_pred_on_non_abstain else None
        ),
        "category_precision_family_on_should_predict": (
            family_hits / n_pred_on_non_abstain if n_pred_on_non_abstain else None
        ),
        "end_to_end_exact_recall": exact_hits / n_should_pred if n_should_pred else None,
        "end_to_end_family_recall": family_hits / n_should_pred if n_should_pred else None,
        "incorrect_prediction_rate_among_predicted": (
            incorrect_pred_total / n_pred if n_pred else None
        ),
        "incorrect_confident_prediction_rate_overall": (
            confident_errors / total if total else None
        ),
        "incorrect_confident_prediction_rate_among_confident": (
            confident_errors / confident_predictions if confident_predictions else None
        ),
        "appropriate_abstention_rate": (
            appropriate_abstentions / n_should_abstain if n_should_abstain else None
        ),
        "false_prediction_on_abstain_rate": (
            false_pred_on_abstain / n_should_abstain if n_should_abstain else None
        ),
        "false_abstention_rate": (false_abstentions / n_should_pred if n_should_pred else None),
        "outcome_counts": dict(Counter(v["outcome"] for v in per_query.values())),
        "per_query": per_query,
    }


def classify_change(
    row_a: dict[str, Any],
    row_b: dict[str, Any],
    page_pref: str,
) -> str:
    """Classify paired B-vs-A query movement combining IR deltas and blind page preference."""
    ndcg_a = row_a["strict"]["ndcg@10"]
    ndcg_b = row_b["strict"]["ndcg@10"]
    d_ndcg = (ndcg_b - ndcg_a) if (ndcg_a is not None and ndcg_b is not None) else 0.0
    d_p3 = row_b["strict"]["p@3"] - row_a["strict"]["p@3"]
    d_p10 = row_b["strict"]["p@10"] - row_a["strict"]["p@10"]
    d_type = (row_b["primary_type_acc@10"] or 0.0) - (row_a["primary_type_acc@10"] or 0.0)

    if (
        d_ndcg <= -0.15
        or d_p3 <= -0.33
        or (page_pref == "A_better" and (d_ndcg < -0.05 or d_type < -0.15))
    ):
        return "serious_regression"
    if page_pref == "A_better" or d_ndcg <= -0.02 or d_p10 <= -0.10:
        return "worse"
    if page_pref == "B_better" or d_ndcg >= 0.02 or d_p10 >= 0.10 or d_p3 >= 0.33:
        return "improved"
    return "no_meaningful_difference"


def _aggregate_subset(
    qids: list[str],
    dataset: FrozenDataset,
    runs_a: dict[str, CapturedSearchRun],
    runs_b: dict[str, CapturedSearchRun],
    scores_a: dict[str, dict[str, Any]],
    scores_b: dict[str, dict[str, Any]],
    predictions: dict[str, PredictorOutput],
    pages: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    subset_ds = (
        dataset.model_copy(
            update={
                "queries": [q for q in dataset.queries if q.query_id in set(qids)],
                "expected_intents": {qid: dataset.expected_intents[qid] for qid in qids},
            }
        )
        if len(qids) < len(dataset.queries)
        else dataset
    )

    def _agg_side(
        scores: dict[str, dict[str, Any]], runs: dict[str, CapturedSearchRun]
    ) -> dict[str, Any]:
        rows = [scores[q] for q in qids]
        out: dict[str, Any] = {"denominators": {"queries": len(qids)}}
        for mode in ("strict", "inclusive"):
            mode_out: dict[str, float | None] = {}
            for key in ("p@1", "p@3", "p@5", "p@10", "mrr@10", "ndcg@5", "ndcg@10"):
                vals = [r[mode][key] for r in rows if r[mode][key] is not None]
                out["denominators"][f"{mode}.{key}"] = len(vals)
                mode_out[key] = round(sum(vals) / len(vals), 5) if vals else None
            out[mode] = mode_out

        irr_macro_vals = [
            r["irrelevant_rate_macro"] for r in rows if r["irrelevant_rate_macro"] is not None
        ]
        out["denominators"]["irrelevant_rate_macro"] = len(irr_macro_vals)
        out["irrelevant_rate_macro"] = (
            round(sum(irr_macro_vals) / len(irr_macro_vals), 5) if irr_macro_vals else None
        )
        tot_irr = sum(r["irrelevant_count_top10"] for r in rows)
        tot_ret = sum(r["returned_top10"] for r in rows)
        out["denominators"]["irrelevant_rate_micro_slots"] = tot_ret
        out["irrelevant_rate_micro"] = round(tot_irr / tot_ret, 5) if tot_ret else None
        out["irrelevant_slot_fraction"] = round(tot_irr / (10.0 * len(qids)), 5) if qids else None

        for acc_k in ("primary_type_acc@1", "primary_type_acc@3", "primary_type_acc@10"):
            avals = [r[acc_k] for r in rows if r[acc_k] is not None]
            out["denominators"][acc_k] = len(avals)
            out[acc_k] = round(sum(avals) / len(avals), 5) if avals else None

        out["latency"] = latency_summary({q: runs[q] for q in qids})
        out["unjudged_top10_total"] = sum(r["unjudged_top10"] for r in rows)
        return out

    agg_a = _agg_side(scores_a, runs_a)
    agg_b = _agg_side(scores_b, runs_b)

    paired_ci: dict[str, dict[str, float | int | None]] = {}
    for metric_path in (
        ("strict", "p@1"),
        ("strict", "p@3"),
        ("strict", "p@5"),
        ("strict", "p@10"),
        ("strict", "mrr@10"),
        ("strict", "ndcg@5"),
        ("strict", "ndcg@10"),
        ("inclusive", "p@1"),
        ("inclusive", "p@3"),
        ("inclusive", "p@10"),
        ("inclusive", "mrr@10"),
    ):
        a_key = f"{metric_path[0]}.{metric_path[1]}"
        deltas = [
            scores_b[q][metric_path[0]][metric_path[1]]
            - scores_a[q][metric_path[0]][metric_path[1]]
            for q in qids
            if scores_b[q][metric_path[0]][metric_path[1]] is not None
            and scores_a[q][metric_path[0]][metric_path[1]] is not None
        ]
        mean_d, lo_d, hi_d = _bootstrap_ci(deltas)
        paired_ci[a_key] = {
            "n": len(deltas),
            "delta_mean": mean_d,
            "ci95_low": lo_d,
            "ci95_high": hi_d,
        }

    # Irrelevant macro paired delta
    irr_deltas = [
        scores_b[q]["irrelevant_rate_macro"] - scores_a[q]["irrelevant_rate_macro"]
        for q in qids
        if scores_b[q]["irrelevant_rate_macro"] is not None
        and scores_a[q]["irrelevant_rate_macro"] is not None
    ]
    irr_mean, irr_lo, irr_hi = _bootstrap_ci(irr_deltas)
    paired_ci["irrelevant_rate_macro"] = {
        "n": len(irr_deltas),
        "delta_mean": irr_mean,
        "ci95_low": irr_lo,
        "ci95_high": irr_hi,
    }

    # Blind page dimensions
    dim_a: dict[str, float | None] = {}
    dim_b: dict[str, float | None] = {}
    dim_ci: dict[str, dict[str, float | int | None]] = {}
    for dim in PAGE_DIMENSIONS:
        vals_a = [getattr(pages[q]["A_lexical"], dim) for q in qids]
        vals_b = [getattr(pages[q]["B_category"], dim) for q in qids]
        dim_a[dim] = round(sum(vals_a) / len(vals_a), 4) if vals_a else None
        dim_b[dim] = round(sum(vals_b) / len(vals_b), 4) if vals_b else None
        m_d, l_d, h_d = _bootstrap_ci([b - a for a, b in zip(vals_a, vals_b)])
        dim_ci[dim] = {"n": len(qids), "delta_mean": m_d, "ci95_low": l_d, "ci95_high": h_d}

    pref_counts = dict(Counter(pages[q]["preference"] for q in qids))
    change_counts = dict(
        Counter(classify_change(scores_a[q], scores_b[q], pages[q]["preference"]) for q in qids)
    )
    cat_pred = score_category_predictions(subset_ds, {q: predictions[q] for q in qids})
    # Strip verbose per_query inside subset rollups to keep JSON clean
    cat_summary = {k: v for k, v in cat_pred.items() if k != "per_query"}

    return {
        "query_count": len(qids),
        "A_lexical": agg_a,
        "B_category": agg_b,
        "paired_delta_ci95": paired_ci,
        "category_prediction": cat_summary,
        "blind_page_evaluation": {
            "A_mean_scores": dim_a,
            "B_mean_scores": dim_b,
            "paired_delta_ci95": dim_ci,
            "preference_counts": pref_counts,
        },
        "change_classification": change_counts,
    }


def compute_full_evaluation(
    dataset: FrozenDataset,
    runs_a: dict[str, CapturedSearchRun],
    runs_b: dict[str, CapturedSearchRun],
    predictions: dict[str, PredictorOutput],
    key_map: UnblindKeyMap,
    item_judgments: list[ItemRelevanceJudgment],
    page_judgments: list[BlindPageJudgment],
) -> dict[str, Any]:
    """Compute complete overall, split, scenario, and department evaluation report."""
    judgments_by_q, pages_by_q = unblind_judgments(key_map, item_judgments, page_judgments)

    scores_a: dict[str, dict[str, Any]] = {}
    scores_b: dict[str, dict[str, Any]] = {}
    for query in dataset.queries:
        qid = query.query_id
        intent = dataset.expected_intents[qid]
        q_judgments = judgments_by_q.get(qid, {})
        scores_a[qid] = score_single_query_run(runs_a[qid], q_judgments, intent)
        scores_b[qid] = score_single_query_run(runs_b[qid], q_judgments, intent)

    all_qids = [q.query_id for q in dataset.queries]
    in_catalog_qids = [
        q.query_id
        for q in dataset.queries
        if not dataset.expected_intents[q.query_id].should_abstain
        and dataset.expected_intents[q.query_id].expected_in_catalog in ("present", "rare")
    ]
    dev_qids = [q.query_id for q in dataset.queries if q.split == "dev"]
    test_qids = [q.query_id for q in dataset.queries if q.split == "test"]
    predicted_only_qids = [qid for qid in all_qids if predictions[qid].status == "predicted"]

    by_scenario: dict[str, Any] = {}
    scenarios = sorted({q.scenario for q in dataset.queries})
    for sc in scenarios:
        sqids = [q.query_id for q in dataset.queries if q.scenario == sc]
        by_scenario[sc] = _aggregate_subset(
            sqids, dataset, runs_a, runs_b, scores_a, scores_b, predictions, pages_by_q
        )

    by_department: dict[str, Any] = {}
    departments = sorted({q.primary_department for q in dataset.queries})
    for dept in departments:
        dqids = [q.query_id for q in dataset.queries if q.primary_department == dept]
        by_department[dept] = _aggregate_subset(
            dqids, dataset, runs_a, runs_b, scores_a, scores_b, predictions, pages_by_q
        )

    cat_full = score_category_predictions(dataset, predictions)
    per_query_summary: list[dict[str, Any]] = []
    for query in dataset.queries:
        qid = query.query_id
        sa = scores_a[qid]
        sb = scores_b[qid]
        pg = pages_by_q[qid]
        change = classify_change(sa, sb, pg["preference"])
        per_query_summary.append(
            {
                "query_id": qid,
                "text": query.text,
                "split": query.split,
                "scenario": query.scenario,
                "department": query.primary_department,
                "A": sa,
                "B": sb,
                "prediction": cat_full["per_query"][qid],
                "predicted_paths": predictions[qid].predicted_category_paths,
                "page_preference": pg["preference"],
                "A_overall_page": pg["A_lexical"].overall_satisfaction,
                "B_overall_page": pg["B_category"].overall_satisfaction,
                "change": change,
            }
        )

    # Note subset_ds validation safeguard: recompute subset with model_construct if len < 20% test
    return {
        "schema_version": "p5-step6-metrics-v1",
        "assessor_kind": "ai_semantic",
        "review_status": "ai_draft",
        "overall": _aggregate_subset(
            all_qids, dataset, runs_a, runs_b, scores_a, scores_b, predictions, pages_by_q
        ),
        "in_catalog_subset": _aggregate_subset(
            in_catalog_qids, dataset, runs_a, runs_b, scores_a, scores_b, predictions, pages_by_q
        ),
        "predicted_only_subset": _aggregate_subset(
            predicted_only_qids,
            dataset,
            runs_a,
            runs_b,
            scores_a,
            scores_b,
            predictions,
            pages_by_q,
        ),
        "splits": {
            "dev": _aggregate_subset(
                dev_qids, dataset, runs_a, runs_b, scores_a, scores_b, predictions, pages_by_q
            ),
            "test": _aggregate_subset(
                test_qids, dataset, runs_a, runs_b, scores_a, scores_b, predictions, pages_by_q
            ),
        },
        "by_scenario": by_scenario,
        "by_department": by_department,
        "per_query": per_query_summary,
    }
