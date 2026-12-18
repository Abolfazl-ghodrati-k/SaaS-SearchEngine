"""Rescore the frozen and fresh Step 9 trials without a running search stack."""

import argparse
import asyncio
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Any

from qualification.relevance.p5_evaluation.collector import capture_predictions
from qualification.relevance.p5_evaluation.contracts import FrozenDataset
from qualification.relevance.p5_evaluation.metrics import _dcg, percentile
from qualification.relevance.p5_evaluation.replay import ARTIFACTS, DATASET

EVIDENCE = Path(__file__).resolve().parents[3] / "docs/p5/evidence/category-step9-20261213.json"
FRESH = DATASET.with_name("p5-category-independent-v1.json")


def ranking(ids: list[str], grades: dict[str, int]) -> dict[str, float | None]:
    """Both arms use the same ideal top ten from their query-specific union."""
    if len(set(ids)) != len(ids) or len(ids) > 10 or any(i not in grades for i in ids):
        raise ValueError("Duplicate, oversized or unjudged top ten")
    scores = [grades[i] for i in ids]
    ideal = _dcg(sorted(grades.values(), reverse=True), 10)
    hits = [int(g >= 3) for g in scores]
    return {
        "p1": sum(hits[:1]),
        "p3": sum(hits[:3]) / 3,
        "p10": sum(hits) / 10,
        "mrr10": 1 / (1 + hits.index(1)) if 1 in hits else 0,
        "ndcg10": _dcg(scores, 10) / ideal if ideal else None,
    }


def category(ids: list[str], expected: list[str], family: list[str], abstain: bool) -> str:
    if not ids:
        return "fallback"
    if not abstain:
        if set(ids).intersection(expected):
            return "exact"
        if set(ids).intersection(family):
            return "family"
    return "error"


def verify_predictions(profiles: Path) -> None:
    """Compare every current decision and fallback against both recorded cohorts."""
    source = json.loads(EVIDENCE.read_bytes())
    if (
        hashlib.sha256((profiles / "catalog/profiles.json").read_bytes()).hexdigest()
        != source["profile"]
    ):
        raise ValueError("Expected the pinned Digikala profile")
    frozen = FrozenDataset.model_validate_json(DATASET.read_bytes())
    queries = [
        frozen.queries[0].model_copy(update={"query_id": k, "text": row["query"]})
        for k, row in source["rows"].items()
    ]
    results = asyncio.run(
        capture_predictions(
            frozen.model_copy(update={"queries": queries}), profiles, profiles / "summary.json"
        )
    )
    for k, row in source["rows"].items():
        decision = results[k]
        accepted = decision.predicted_category_ids if decision.ranking_boost_applied else []
        if (
            not decision.deterministic_replay
            or accepted != row["ids"]
            or row["reason"] != decision.reason
        ):
            raise ValueError(f"Decision drift or failed replay at {k}")


def evaluate() -> dict[str, Any]:
    source = json.loads(EVIDENCE.read_bytes())

    def load(path: Path) -> Any:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != source["sha256"][path.name]:
            raise ValueError(f"Unverified scoring input {path.name}")
        return json.loads(raw)

    dataset = load(DATASET)
    fresh = load(FRESH)
    key = load(ARTIFACTS / "unblind_key_revealed.json")
    pages = {j["query_id"]: j for j in load(ARTIFACTS / "page_judgments.json")}
    prior = {s: load(ARTIFACTS / f"runs_{s}.json") for s in ("a", "b")}
    by_anon = {
        (j["query_id"], j["anon_item_id"]): j["grade"]
        for j in load(ARTIFACTS / "item_judgments.json")
    }
    original = {q["query_id"]: q for q in dataset["queries"]}
    extra = {f"fresh-{i:02}": q for i, q in enumerate(fresh, 1)}
    if set(extra.values()) & {q["text"] for q in original.values()} or set(original) | set(
        extra
    ) != set(source["rows"]):
        raise ValueError("Missing or repeated queries")
    rows = {}
    for k, r in source["rows"].items():
        a, b = r["a"], r["b"]
        q = r["query"]
        if k in original:
            intent = dataset["expected_intents"][k]
            if (
                q != original[k]["text"]
                or a["ids"] != [i["item_id"] for i in prior["a"][k]["items"][:10]]
                or a["total"] != prior["a"][k]["item_total"]
            ):
                raise ValueError(f"Baseline drift for {k}")
            abstain = intent["should_abstain"]
            outcome = category(
                r["ids"],
                intent["acceptable_category_ids"],
                intent["acceptable_category_family"],
                abstain,
            )
        else:
            if q != extra[k]:
                raise ValueError("Independent query changed")
            abstain = not fresh[q]
            outcome = category(r["labels"], fresh[q], [], abstain)
        pool = set(a["ids"]) | set(b["ids"])
        grades = {
            m["item_id"]: by_anon[k, m["anon_item_id"]]
            for m in key["items_by_query"].get(k, [])
            if m["item_id"] in pool
        }
        added = r.get("new_grades", {})
        if set(added) != pool - grades.keys() or any(
            type(g) is not int or not 0 <= g <= 4 for g in added.values()
        ):
            raise ValueError(f"Invalid grade coverage for {k}")
        grades.update(added)
        if "blind_page" in r:
            page = r["blind_page"]
            if page["x_arm"] not in ("a", "b") or any(not 0 <= page[v] <= 10 for v in ("x", "y")):
                raise ValueError(f"Invalid blind scores for {k}")
            x, y = page["x"], page["y"]
            sa, sb = (x, y) if page["x_arm"] == "a" else (y, x)
        else:
            old = prior["b"][k]
            same = b["ids"] == a["ids"] and b["total"] == a["total"]
            if not same and (
                b["ids"] != [i["item_id"] for i in old["items"][:10]]
                or b["total"] != old["item_total"]
            ):
                raise ValueError(f"A changed page needs blind review for {k}")
            j = pages[k]
            x, y = (
                j["page_x_scores"]["overall_satisfaction"],
                j["page_y_scores"]["overall_satisfaction"],
            )
            sa, sb = (x, y) if key["pages_by_query"][k]["page_x_config"] == "A_lexical" else (y, x)
            if same:
                sb = sa
        rows[k] = dict(
            split=original[k]["split"] if k in original else "fresh",
            expected=not abstain,
            outcome=outcome,
            changed=a["ids"] != b["ids"],
            new_items=len(added),
            new_page="blind_page" in r,
            a=ranking(a["ids"], grades) | {"satisfaction": sa},
            b=ranking(b["ids"], grades) | {"satisfaction": sb},
        )

    result = {}
    for split in ("all", "dev", "test", "fresh"):
        ids = [
            k for k, v in rows.items() if (split == "all" and k in original) or v["split"] == split
        ]
        values = [rows[k] for k in ids]
        counts = Counter(v["outcome"] for v in values)
        accepted = len(ids) - counts["fallback"]
        correct = accepted - counts["error"]
        expected = sum(v["expected"] for v in values)
        scores = {}
        for arm in ("a", "b"):
            scores[arm] = {
                metric: mean(sample)
                if (sample := [r[arm][metric] for r in values if r[arm][metric] is not None])
                else None
                for metric in values[0][arm]
            }

        def timing(field: str) -> dict[str, float | None]:
            times = sorted(
                source["rows"][k]["predict_ms"]
                if field == "resolver"
                else source["rows"][k][field]["ms"]
                for k in ids
            )
            return {f"p{p}": percentile(times, p) for p in (50, 95, 99)}

        suggestions = [source["rows"][k]["choices"] for k in ids if "choices" in source["rows"][k]]
        choices = [c for options in suggestions for c in options]
        result[split] = dict(
            suggestions=dict(
                queries=len(suggestions),
                choices=len(choices),
                represented_at_4=sum(c["hits_at_4"] > 0 for c in choices),
                scoped_items_checked=sum(len(c["first_ids"]) for c in choices),
                ambiguous_controls=sum(
                    original[k]["scenario"] == "ambiguous_name" and not rows[k]["expected"]
                    for k in ids
                    if k in original
                ),
            ),
            n=len(ids),
            expected=expected,
            accepted=accepted,
            **counts,
            coverage=accepted / len(ids),
            family_recall=correct / expected,
            family_precision=correct / accepted if accepted else None,
            confident_error=counts["error"] / accepted if accepted else None,
            changed=sum(v["changed"] for v in values),
            new_grades=sum(v["new_items"] for v in values),
            blind_pages=sum(v["new_page"] for v in values),
            ndcg_n=sum(v["a"]["ndcg10"] is not None for v in values),
            wins=sum(v["a"]["satisfaction"] < v["b"]["satisfaction"] for v in values),
            losses=[
                source["rows"][k]["query"]
                for k in ids
                if rows[k]["a"]["satisfaction"] > rows[k]["b"]["satisfaction"]
            ],
            scores=scores,
            latency_ms={s: timing(s) for s in ("a", "b", "resolver")},
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profiles", type=Path, help="Also rerun the resolver on the pinned catalog"
    )
    args = parser.parse_args()
    report = evaluate()
    if args.profiles:
        verify_predictions(args.profiles)
    print(json.dumps(report, ensure_ascii=False, indent=2))
