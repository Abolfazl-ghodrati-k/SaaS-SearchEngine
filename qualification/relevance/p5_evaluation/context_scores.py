"""Rescore a revision against immutable Step 9 item IDs and blind judgments."""

import argparse
import json
from collections import Counter
from statistics import mean

from qualification.relevance.p5_evaluation.replay import ARTIFACTS, DATASET
from qualification.relevance.p5_evaluation.step9 import EVIDENCE, FRESH, category, evaluate, ranking

DELTA = EVIDENCE.with_name("category-context-20261218.json")


def score(path=DELTA):
    old = evaluate()
    source = json.loads(EVIDENCE.read_bytes())
    delta = json.loads(path.read_bytes())
    if source["profile"] != delta["profile"] or source["rows"].keys() != delta["rows"].keys():
        raise ValueError("Profile or cohort drift")
    frozen = json.loads(DATASET.read_bytes())
    fresh = json.loads(FRESH.read_bytes())
    splits = {q["query_id"]: q["split"] for q in frozen["queries"]}
    key = json.loads((ARTIFACTS / "unblind_key_revealed.json").read_bytes())
    pages = {j["query_id"]: j for j in json.loads((ARTIFACTS / "page_judgments.json").read_bytes())}
    grades = {
        (j["query_id"], j["anon_item_id"]): j["grade"]
        for j in json.loads((ARTIFACTS / "item_judgments.json").read_bytes())
    }
    rows = {}
    for k, before in source["rows"].items():
        change = delta["rows"][k]
        q = before["query"]
        if k in splits:
            intent = frozen["expected_intents"][k]
            outcome = category(
                change["ids"],
                intent["acceptable_category_ids"],
                intent["acceptable_category_family"],
                intent["should_abstain"],
            )
        else:
            outcome = category(change["labels"], fresh[q], [], not fresh[q])
        a = before["a"]["ids"]
        b = change["top"]
        pool = set(a + b)
        known = {
            item["item_id"]: grades[k, item["anon_item_id"]]
            for item in key["items_by_query"].get(k, [])
        }
        known.update(before.get("new_grades", {}))
        added = change.get("grades", {})
        if set(added) != pool - set(a + before["b"]["ids"]) or any(
            type(g) is not int or not 0 <= g <= 4 for g in added.values()
        ):
            raise ValueError(f"Grade coverage mismatch for {k}")
        known.update(added)
        relevant = {i: known[i] for i in pool}
        if b not in (a, before["b"]["ids"]):
            page = change["blind_page"]
        elif "blind_page" in before:
            page = before["blind_page"]
        else:
            prior = pages[k]
            page = {
                "x": prior["page_x_scores"]["overall_satisfaction"],
                "y": prior["page_y_scores"]["overall_satisfaction"],
                "x_arm": "a" if key["pages_by_query"][k]["page_x_config"] == "A_lexical" else "b",
            }
        if page["x_arm"] not in ("a", "b") or any(not 0 <= page[v] <= 10 for v in ("x", "y")):
            raise ValueError("Invalid page judgment")
        sa, sb = (page["x"], page["y"]) if page["x_arm"] == "a" else (page["y"], page["x"])
        if a == b:
            sb = sa
        rows[k] = dict(
            q=q,
            outcome=outcome,
            changed=a != b,
            a=ranking(a, relevant) | {"satisfaction": sa},
            b=ranking(b, relevant) | {"satisfaction": sb},
        )
    results = {}
    for split in old:
        values = [
            r
            for k, r in rows.items()
            if (split == "all" and k in splits) or splits.get(k, "fresh") == split
        ]
        counts = Counter(r["outcome"] for r in values)
        accepted = len(values) - counts["fallback"]
        correct = accepted - counts["error"]
        scores = {
            arm: {
                field: mean(r[arm][field] for r in values if r[arm][field] is not None)
                for field in values[0][arm]
            }
            for arm in ("a", "b")
        }
        results[split] = dict(
            n=len(values),
            accepted=accepted,
            **counts,
            coverage=accepted / len(values),
            family_precision=correct / accepted if accepted else None,
            family_recall=correct / old[split]["expected"],
            changed=sum(r["changed"] for r in values),
            wins=sum(r["b"]["satisfaction"] > r["a"]["satisfaction"] for r in values),
            losses=[r["q"] for r in values if r["b"]["satisfaction"] < r["a"]["satisfaction"]],
            scores=scores,
        )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", type=int, choices=(12, 13), default=12)
    args = parser.parse_args()
    path = DELTA if args.revision == 12 else DELTA.with_name("category-rev13-20261218.json")
    print(json.dumps(score(path), indent=2, ensure_ascii=False))
