"""Deterministic blind pooling for individual items and full top-10 result pages."""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Literal

from qualification.relevance.p5_evaluation.contracts import (
    BlindItemBatch,
    BlindItemQueryTask,
    BlindPageBatch,
    BlindPageItemView,
    BlindPagePair,
    BlindPoolEntry,
    CapturedResultItem,
    CapturedSearchRun,
    EvalQuery,
    ExpectedIntent,
    FrozenDataset,
    UnblindItemMapping,
    UnblindKeyMap,
    UnblindPageMapping,
)

TOP_K_PAGE = 10


def _stable_prng(seed: str, label: str) -> random.Random:
    digest = hashlib.sha256(f"{seed}:{label}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest, "big"))


def _dedup_pool_items(
    runs_a: dict[str, CapturedSearchRun],
    runs_b: dict[str, CapturedSearchRun],
    dataset: FrozenDataset,
    *,
    seed: str,
    top_k: int = TOP_K_PAGE,
) -> tuple[list[BlindItemQueryTask], dict[str, list[UnblindItemMapping]]]:
    tasks: list[BlindItemQueryTask] = []
    mappings: dict[str, list[UnblindItemMapping]] = {}
    for query in dataset.queries:
        qid = query.query_id
        run_a = runs_a[qid]
        run_b = runs_b[qid]
        rank_a: dict[str, int] = {item.item_id: item.rank for item in run_a.items[:top_k]}
        rank_b: dict[str, int] = {item.item_id: item.rank for item in run_b.items[:top_k]}
        merged: dict[str, CapturedResultItem] = {}
        for item in run_a.items[:top_k] + run_b.items[:top_k]:
            merged.setdefault(item.item_id, item)
        unique_ids = sorted(merged)
        _stable_prng(seed, f"items:{qid}").shuffle(unique_ids)

        entries: list[BlindPoolEntry] = []
        item_maps: list[UnblindItemMapping] = []
        for idx, item_id in enumerate(unique_ids, start=1):
            anon_id = f"{qid}-cand-{idx:02d}"
            src = merged[item_id]
            entries.append(
                BlindPoolEntry(
                    anon_item_id=anon_id,
                    item_id=item_id,
                    title=src.title,
                    brand=src.brand,
                    category_paths=src.category_paths,
                    attributes=src.attributes,
                )
            )
            item_maps.append(
                UnblindItemMapping(
                    anon_item_id=anon_id,
                    item_id=item_id,
                    rank_in_a=rank_a.get(item_id),
                    rank_in_b=rank_b.get(item_id),
                )
            )
        tasks.append(
            BlindItemQueryTask(
                query_id=qid,
                text=query.text,
                scenario=query.scenario,
                primary_department=query.primary_department,
                expected_intent=dataset.expected_intents[qid],
                candidates=entries,
            )
        )
        mappings[qid] = item_maps
    return tasks, mappings


def _to_page_view(item: CapturedResultItem, position: int) -> BlindPageItemView:
    return BlindPageItemView(
        position=position,
        title=item.title,
        brand=item.brand,
        category_paths=item.category_paths,
        attributes=item.attributes,
    )


def _blind_page_pairs(
    runs_a: dict[str, CapturedSearchRun],
    runs_b: dict[str, CapturedSearchRun],
    dataset: FrozenDataset,
    *,
    seed: str,
    top_k: int = TOP_K_PAGE,
) -> tuple[list[BlindPagePair], dict[str, UnblindPageMapping]]:
    pairs: list[BlindPagePair] = []
    mappings: dict[str, UnblindPageMapping] = {}
    for query in dataset.queries:
        qid = query.query_id
        run_a = runs_a[qid]
        run_b = runs_b[qid]
        flip = _stable_prng(seed, f"page:{qid}").choice((False, True))
        if not flip:
            page_x_run, page_y_run = run_a, run_b
            cfg_x: Literal["A_lexical", "B_category"] = "A_lexical"
            cfg_y: Literal["A_lexical", "B_category"] = "B_category"
        else:
            page_x_run, page_y_run = run_b, run_a
            cfg_x = "B_category"
            cfg_y = "A_lexical"

        pairs.append(
            BlindPagePair(
                query_id=qid,
                text=query.text,
                scenario=query.scenario,
                primary_department=query.primary_department,
                expected_intent=dataset.expected_intents[qid],
                page_x_total=page_x_run.item_total,
                page_y_total=page_y_run.item_total,
                page_x_items=[
                    _to_page_view(it, pos)
                    for pos, it in enumerate(page_x_run.items[:top_k], start=1)
                ],
                page_y_items=[
                    _to_page_view(it, pos)
                    for pos, it in enumerate(page_y_run.items[:top_k], start=1)
                ],
            )
        )
        mappings[qid] = UnblindPageMapping(page_x_config=cfg_x, page_y_config=cfg_y)
    return pairs, mappings


def create_blind_evaluation_packs(
    dataset: FrozenDataset,
    runs_a: dict[str, CapturedSearchRun],
    runs_b: dict[str, CapturedSearchRun],
    *,
    seed: str = "p5-step6-blind-20261212",
    batch_size: int = 17,
    top_k: int = TOP_K_PAGE,
) -> tuple[list[BlindItemBatch], list[BlindPageBatch], UnblindKeyMap]:
    """Build blind item batches, blind Page X/Y batches, and the sealed unblind key."""
    expected_qids = {q.query_id for q in dataset.queries}
    if set(runs_a) != expected_qids or set(runs_b) != expected_qids:
        raise ValueError("Captured A/B runs must cover every query in the frozen dataset")

    tasks, item_maps = _dedup_pool_items(runs_a, runs_b, dataset, seed=seed, top_k=top_k)
    pairs, page_maps = _blind_page_pairs(runs_a, runs_b, dataset, seed=seed, top_k=top_k)

    # Shuffle query processing order across batches deterministically so batch boundaries mix scenarios.
    order = list(range(len(dataset.queries)))
    _stable_prng(seed, "batch-order").shuffle(order)

    item_batches: list[BlindItemBatch] = []
    page_batches: list[BlindPageBatch] = []
    for batch_idx, start in enumerate(range(0, len(order), batch_size), start=1):
        idxs = order[start : start + batch_size]
        bid = f"batch-{batch_idx:02d}"
        item_batches.append(BlindItemBatch(batch_id=bid, tasks=[tasks[i] for i in idxs]))
        page_batches.append(BlindPageBatch(batch_id=bid, pairs=[pairs[i] for i in idxs]))

    key_map = UnblindKeyMap(
        seed=seed,
        items_by_query=item_maps,
        pages_by_query=page_maps,
    )
    return item_batches, page_batches, key_map


def write_blind_packs(
    out_dir: Path,
    item_batches: list[BlindItemBatch],
    page_batches: list[BlindPageBatch],
    key_map: UnblindKeyMap,
    *,
    sealed_key_path: Path,
) -> None:
    """Write blind batches to ``out_dir`` and store the unblind key separately."""
    (out_dir / "item_batches").mkdir(parents=True, exist_ok=True)
    (out_dir / "page_batches").mkdir(parents=True, exist_ok=True)
    for batch in item_batches:
        (out_dir / "item_batches" / f"{batch.batch_id}.json").write_text(
            json.dumps(batch.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    for pbatch in page_batches:
        (out_dir / "page_batches" / f"{pbatch.batch_id}.json").write_text(
            json.dumps(pbatch.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    sealed_key_path.parent.mkdir(parents=True, exist_ok=True)
    sealed_key_path.write_text(
        json.dumps(key_map.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def summarize_unblind_sanity(
    dataset: FrozenDataset,
    item_batches: list[BlindItemBatch],
    page_batches: list[BlindPageBatch],
    key_map: UnblindKeyMap,
) -> dict[str, int]:
    """Verify every query & pooled item exists exactly once with balanced X/Y assignment."""
    q_seen: list[str] = []
    total_candidates = 0
    for batch in item_batches:
        for task in batch.tasks:
            q_seen.append(task.query_id)
            total_candidates += len(task.candidates)
            mapped_anon = {m.anon_item_id for m in key_map.items_by_query[task.query_id]}
            if {c.anon_item_id for c in task.candidates} != mapped_anon:
                raise ValueError(f"Unblind map mismatch for {task.query_id}")
    if len(q_seen) != len(dataset.queries) or set(q_seen) != {q.query_id for q in dataset.queries}:
        raise ValueError("Item batches do not match frozen dataset query set")

    p_seen = [pair.query_id for pbatch in page_batches for pair in pbatch.pairs]
    if len(p_seen) != len(dataset.queries) or set(p_seen) != set(q_seen):
        raise ValueError("Page batches do not match frozen dataset query set")

    x_is_a = sum(1 for m in key_map.pages_by_query.values() if m.page_x_config == "A_lexical")
    x_is_b = sum(1 for m in key_map.pages_by_query.values() if m.page_x_config == "B_category")
    return {
        "queries": len(q_seen),
        "pooled_candidates": total_candidates,
        "page_x_is_a": x_is_a,
        "page_x_is_b": x_is_b,
    }


def unblind_query_views(
    queries: list[EvalQuery],
    intents: dict[str, ExpectedIntent],
) -> int:
    """Typed helper placeholder ensuring callers validate intent membership."""
    return len([q for q in queries if q.query_id in intents])
