"""Resumable checkpoint store and CLI workflow for blind AI semantic judgments."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from qualification.relevance.p5_evaluation.contracts import (
    GRADE_LABELS,
    BlindItemBatch,
    BlindPageBatch,
    BlindPageJudgment,
    CapturedSearchRun,
    EvalContract,
    FrozenDataset,
    ItemRelevanceJudgment,
    PredictorOutput,
    UnblindKeyMap,
)
from qualification.relevance.p5_evaluation.reporting import extract_diagnostics


class ItemBatchSubmission(EvalContract):
    """Validated AI semantic judgments for one blind pooled-item batch."""

    batch_id: str
    judgments: list[ItemRelevanceJudgment]


class PageBatchSubmission(EvalContract):
    """Validated AI semantic judgments for one blind Page X vs Page Y batch."""

    batch_id: str
    judgments: list[BlindPageJudgment]


def validate_and_save_item_batch(
    batch_file: Path,
    raw_submission: dict[str, Any] | str,
    checkpoint_dir: Path,
) -> Path:
    """Validate 100% completeness of item judgments against the blind batch before saving."""
    batch = BlindItemBatch.model_validate_json(batch_file.read_bytes())
    payload = json.loads(raw_submission) if isinstance(raw_submission, str) else raw_submission
    sub = ItemBatchSubmission.model_validate(payload)
    if sub.batch_id != batch.batch_id:
        raise ValueError(f"Batch ID mismatch: expected {batch.batch_id}, got {sub.batch_id}")

    expected = {(t.query_id, c.anon_item_id) for t in batch.tasks for c in t.candidates}
    observed_keys = [(j.query_id, j.anon_item_id) for j in sub.judgments]
    if len(observed_keys) != len(set(observed_keys)):
        raise ValueError(f"Duplicate item judgments inside {batch.batch_id}")
    if set(observed_keys) != expected:
        missing = sorted(expected - set(observed_keys))
        extra = sorted(set(observed_keys) - expected)
        raise ValueError(
            f"Incomplete/mismatched item batch {batch.batch_id}: "
            f"missing={len(missing)} ({missing[:3]}), extra={len(extra)} ({extra[:3]})"
        )

    out_dir = checkpoint_dir / "item_batches"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{batch.batch_id}.judgments.json"
    out_path.write_text(
        json.dumps(sub.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return out_path


def validate_and_save_page_batch(
    batch_file: Path,
    raw_submission: dict[str, Any] | str,
    checkpoint_dir: Path,
) -> Path:
    """Validate 100% completeness of blind Page X/Y judgments before saving."""
    batch = BlindPageBatch.model_validate_json(batch_file.read_bytes())
    payload = json.loads(raw_submission) if isinstance(raw_submission, str) else raw_submission
    sub = PageBatchSubmission.model_validate(payload)
    if sub.batch_id != batch.batch_id:
        raise ValueError(f"Page batch ID mismatch: expected {batch.batch_id}, got {sub.batch_id}")

    expected = {p.query_id for p in batch.pairs}
    observed = [j.query_id for j in sub.judgments]
    if len(observed) != len(set(observed)):
        raise ValueError(f"Duplicate page judgments inside {batch.batch_id}")
    if set(observed) != expected:
        missing = sorted(expected - set(observed))
        raise ValueError(f"Incomplete page batch {batch.batch_id}: missing={missing}")

    out_dir = checkpoint_dir / "page_batches"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{batch.batch_id}.page_judgments.json"
    out_path.write_text(
        json.dumps(sub.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return out_path


def load_all_checkpoints(
    checkpoint_dir: Path,
) -> tuple[list[ItemRelevanceJudgment], list[BlindPageJudgment]]:
    """Load and validate all completed resumable batch judgment files."""
    item_judgments: list[ItemRelevanceJudgment] = []
    for path in sorted((checkpoint_dir / "item_batches").glob("*.judgments.json")):
        item_sub = ItemBatchSubmission.model_validate_json(path.read_bytes())
        item_judgments.extend(item_sub.judgments)

    page_judgments: list[BlindPageJudgment] = []
    for path in sorted((checkpoint_dir / "page_batches").glob("*.page_judgments.json")):
        page_sub = PageBatchSubmission.model_validate_json(path.read_bytes())
        page_judgments.extend(page_sub.judgments)

    return item_judgments, page_judgments


def finalize_evaluation_artifacts(
    dataset_path: Path,
    artifacts_dir: Path,
    checkpoint_dir: Path,
    sealed_key_path: Path,
) -> dict[str, Any]:
    """Unblind verified checkpoints, compute metrics & diagnostics, and persist results."""
    dataset = FrozenDataset.model_validate_json(dataset_path.read_bytes())
    raw_a = json.loads((artifacts_dir / "runs_a.json").read_bytes())
    raw_b = json.loads((artifacts_dir / "runs_b.json").read_bytes())
    raw_p = json.loads((artifacts_dir / "predictions.json").read_bytes())
    runs_a = {k: CapturedSearchRun.model_validate(v) for k, v in raw_a.items()}
    runs_b = {k: CapturedSearchRun.model_validate(v) for k, v in raw_b.items()}
    preds = {k: PredictorOutput.model_validate(v) for k, v in raw_p.items()}
    key_map = UnblindKeyMap.model_validate_json(sealed_key_path.read_bytes())

    item_judgments, page_judgments = load_all_checkpoints(checkpoint_dir)
    diagnostics = extract_diagnostics(
        dataset, runs_a, runs_b, preds, key_map, item_judgments, page_judgments
    )

    # Persist canonical flat judgment records (transparently labeled ai_semantic / ai_draft).
    (artifacts_dir / "item_judgments.json").write_text(
        json.dumps(
            [j.model_dump(mode="json") for j in item_judgments], ensure_ascii=False, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    (artifacts_dir / "page_judgments.json").write_text(
        json.dumps(
            [p.model_dump(mode="json") for p in page_judgments], ensure_ascii=False, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    (artifacts_dir / "unblind_key_revealed.json").write_text(
        json.dumps(key_map.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (artifacts_dir / "evaluation_metrics.json").write_text(
        json.dumps(diagnostics["metrics"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (artifacts_dir / "comparison_and_diagnostics.json").write_text(
        json.dumps(
            {k: v for k, v in diagnostics.items() if k != "metrics"},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return diagnostics


def build_compact_judge_prompt_view(
    batch_file: Path,
    out_file: Path,
    *,
    kind: str,
) -> None:
    """Create a token-tight JSON view retaining full semantic evidence for subagent judges."""
    if kind == "items":
        batch = BlindItemBatch.model_validate_json(batch_file.read_bytes())
        compact_tasks = []
        for t in batch.tasks:
            compact_tasks.append(
                {
                    "query_id": t.query_id,
                    "q": t.text,
                    "scenario": t.scenario,
                    "dept": t.primary_department,
                    "intent": t.expected_intent.primary_intent,
                    "product_type": t.expected_intent.expected_product_type,
                    "expected_cats": t.expected_intent.acceptable_category_paths,
                    "attrs": t.expected_intent.important_attributes,
                    "should_abstain": t.expected_intent.should_abstain,
                    "notes": t.expected_intent.reasoning,
                    "candidates": [
                        {
                            "id": c.anon_item_id,
                            "title": c.title,
                            "brand": c.brand,
                            "cats": c.category_paths,
                            **(
                                {"extra": extra}
                                if (
                                    extra := {
                                        k: v
                                        for k, v in c.attributes.items()
                                        if k
                                        not in (
                                            "brand",
                                            "source_category",
                                            "source_category_2",
                                            "source_department",
                                        )
                                    }
                                )
                                else {}
                            ),
                        }
                        for c in t.candidates
                    ],
                }
            )
        out_file.write_text(
            json.dumps(
                {"batch_id": batch.batch_id, "grade_rubric": GRADE_LABELS, "tasks": compact_tasks},
                ensure_ascii=False,
                indent=1,
            )
            + "\n",
            encoding="utf-8",
        )
    elif kind == "pages":
        pbatch = BlindPageBatch.model_validate_json(batch_file.read_bytes())
        compact_pairs = []
        for p in pbatch.pairs:
            compact_pairs.append(
                {
                    "query_id": p.query_id,
                    "q": p.text,
                    "scenario": p.scenario,
                    "intent": p.expected_intent.primary_intent,
                    "product_type": p.expected_intent.expected_product_type,
                    "attrs": p.expected_intent.important_attributes,
                    "should_abstain": p.expected_intent.should_abstain,
                    "expected_in_catalog": p.expected_intent.expected_in_catalog,
                    "page_x_total": p.page_x_total,
                    "page_x": [
                        {
                            "pos": it.position,
                            "title": it.title,
                            "brand": it.brand,
                            "cats": it.category_paths,
                        }
                        for it in p.page_x_items
                    ],
                    "page_y_total": p.page_y_total,
                    "page_y": [
                        {
                            "pos": it.position,
                            "title": it.title,
                            "brand": it.brand,
                            "cats": it.category_paths,
                        }
                        for it in p.page_y_items
                    ],
                }
            )
        out_file.write_text(
            json.dumps(
                {"batch_id": pbatch.batch_id, "pairs": compact_pairs},
                ensure_ascii=False,
                indent=1,
            )
            + "\n",
            encoding="utf-8",
        )
    else:
        raise ValueError(f"Unknown compact view kind: {kind}")


def prepare_all_compact_views(blind_dir: Path, compact_dir: Path) -> dict[str, int]:
    """Generate compact read-only views for every blind item and page batch."""
    (compact_dir / "item_batches").mkdir(parents=True, exist_ok=True)
    (compact_dir / "page_batches").mkdir(parents=True, exist_ok=True)
    item_batches = sorted((blind_dir / "item_batches").glob("batch-*.json"))
    page_batches = sorted((blind_dir / "page_batches").glob("batch-*.json"))
    for p in item_batches:
        build_compact_judge_prompt_view(p, compact_dir / "item_batches" / p.name, kind="items")
    for p in page_batches:
        build_compact_judge_prompt_view(p, compact_dir / "page_batches" / p.name, kind="pages")
    return {"item_batches": len(item_batches), "page_batches": len(page_batches)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    fin = sub.add_parser("finalize", help="Unblind checkpoints and compute full evaluation report")
    fin.add_argument("--dataset", type=Path, required=True)
    fin.add_argument("--artifacts", type=Path, required=True)
    fin.add_argument("--checkpoints", type=Path, required=True)
    fin.add_argument("--sealed-key", type=Path, required=True)

    prep = sub.add_parser("prepare-compact", help="Create compact judge input files per batch")
    prep.add_argument("--blind-dir", type=Path, required=True)
    prep.add_argument("--compact-dir", type=Path, required=True)

    save = sub.add_parser("save-batch", help="Validate and persist one batch submission JSON")
    save.add_argument("--kind", choices=("items", "pages"), required=True)
    save.add_argument("--batch-file", type=Path, required=True)
    save.add_argument("--submission-file", type=Path, required=True)
    save.add_argument("--checkpoints", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.cmd == "prepare-compact":
        counts = prepare_all_compact_views(args.blind_dir, args.compact_dir)
        print(json.dumps(counts, indent=2))
    elif args.cmd == "save-batch":
        raw_sub = args.submission_file.read_text(encoding="utf-8")
        if args.kind == "items":
            saved = validate_and_save_item_batch(args.batch_file, raw_sub, args.checkpoints)
        else:
            saved = validate_and_save_page_batch(args.batch_file, raw_sub, args.checkpoints)
        print(str(saved))
    elif args.cmd == "finalize":
        diag = finalize_evaluation_artifacts(
            args.dataset, args.artifacts, args.checkpoints, args.sealed_key
        )
        m = diag["metrics"]["overall"]
        print(
            json.dumps(
                {
                    "queries": m["query_count"],
                    "A_strict_ndcg@10": m["A_lexical"]["strict"]["ndcg@10"],
                    "B_strict_ndcg@10": m["B_category"]["strict"]["ndcg@10"],
                    "A_strict_p@10": m["A_lexical"]["strict"]["p@10"],
                    "B_strict_p@10": m["B_category"]["strict"]["p@10"],
                    "page_preferences": m["blind_page_evaluation"]["preference_counts"],
                    "change_counts": m["change_classification"],
                    "review_queue_len": len(diag["prioritized_human_review_queue"]),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
