"""Paired V2 captures against two owned local APIs; relevance stays unreviewed."""

import argparse
import json
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from qualification.relevance.predict_categories import QUERIES
from scripts.build_experiment_fixture import Api, write_json
from search_platform.configuration.settings import Settings


def capture(api: Api, credential: dict, snapshot: dict, payload: dict) -> dict:
    items, context, cursor, total, policy, pages = [], None, None, None, None, 0
    started = time.monotonic()
    replay_equal = True
    try:
        while len(items) < 50:
            key = str(uuid4())
            value = api.request("POST", "/v2/search", payload, credential, key=key)
            replay = api.request("POST", "/v2/search", payload, credential, key=key)
            replay_equal &= value == replay
            assert value["generation_id"] == snapshot["generation_id"]
            assert value["total_scope"] == "indexed_pit_matches"
            assert value["total_relation"] == "exact"
            current = (value["compiled_semantic_digest"], value["policy"]["digest"])
            assert policy is None or policy == current
            policy = current
            assert total is None or total == value["item_total"]
            total = value["item_total"]
            pages += 1
            context = (value.get("context") or {}).get("token") or context
            items.extend(item["item_id"] for item in value["items"])
            cursor = value["next_cursor"]
            if not cursor:
                break
            payload = {"cursor": cursor}
        assert len(set(items)) == len(items)
        assert replay_equal
        return {
            "ids": items,
            "item_total": total,
            "policy": policy,
            "pages": pages,
            "exhausted": not cursor,
            "replay_equal": replay_equal,
            "elapsed_ms": round(1000 * (time.monotonic() - started), 3),
        }
    finally:
        if context:
            api.refresh(credential)
            released = api.client.post(
                "/v2/search/contexts/release",
                json={"context": context},
                headers={"Authorization": "Bearer " + credential["access_token"]},
                timeout=30,
            )
            if released.status_code != 204:
                raise RuntimeError("Private ranking capture failed to release its context")


def run(args: argparse.Namespace) -> dict:
    for origin in (args.baseline_api, args.candidate_api):
        parsed = urlsplit(origin)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in ("127.0.0.1", "localhost")
            or parsed.username
        ):
            raise ValueError("Paired qualification requires owned loopback APIs")
    args.output.mkdir(mode=0o700)
    settings = Settings()
    snapshot = json.loads((args.fixture / "snapshot.json").read_bytes())
    credential = json.loads((args.fixture / "customer.json").read_bytes())
    assert all(credential[k] == snapshot[k] for k in ("tenant_id", "source_id"))
    queries = json.loads(QUERIES.read_bytes())
    sample = json.loads((args.fixture / "sample.json").read_bytes())
    sku = sample[0]["identifiers"][0]
    # Scope IDs require a tenant's facet policy; explicit categories are covered
    # by service/route tests, rather than inventing a scope for this fixture.
    cases = [
        {
            "id": q["id"],
            "payload": {"q": q["text"], "size": 25, "facet_groups": []},
            "expect_same": q.get("must_abstain", False),
        }
        for q in queries
        if not q.get("explicit_category") and not q.get("protected_identifier")
    ]
    cases += [
        {
            "id": "protected-sku",
            "payload": {
                "q": "کفش",
                "protected_identifiers": [{"field": "sku", "value": sku}],
                "size": 25,
                "facet_groups": [],
            },
            "expect_same": True,
        },
        {
            "id": "structured-sku",
            "payload": {
                "q": "کفش",
                "filters": [{"field": "sku", "operator": "equals", "value": sku}],
                "size": 25,
                "facet_groups": [],
            },
            "expect_same": True,
        },
        {
            "id": "explicit-text-mode",
            "payload": {
                "q": "خودکار قرمز",
                "text_mode": "all_words",
                "size": 25,
                "facet_groups": [],
            },
            "expect_same": True,
        },
    ]
    records, errors = {}, []
    for mode, origin in (("baseline", args.baseline_api), ("candidate", args.candidate_api)):
        rows = []
        with httpx.Client(base_url=origin, trust_env=False) as client:
            api = Api(client, settings, time.monotonic() + 600)
            login = api.request(
                "POST", "/v1/auth/login", {k: credential[k] for k in ("email", "password")}
            )
            assert login["account"]["tenant_id"] == snapshot["tenant_id"]
            credential.update(
                access_token=login["access_token"], refresh_token=login["refresh_token"]
            )
            for case in cases:
                try:
                    result = capture(api, credential, snapshot, case["payload"])
                    rows.append({"query_id": case["id"], **result})
                except Exception as exc:
                    errors.append(
                        {"mode": mode, "query_id": case["id"], "error": type(exc).__name__}
                    )
        records[mode] = rows
        write_json(args.output / (mode + ".json"), rows, private=True, initial=True)
    comparisons = []
    by_id = {mode: {r["query_id"]: r for r in rows} for mode, rows in records.items()}
    for case in cases:
        if any(case["id"] not in by_id[m] for m in by_id):
            continue
        old, new = (by_id[m][case["id"]] for m in ("baseline", "candidate"))
        same = old["ids"] == new["ids"]
        if old["item_total"] != new["item_total"] or old["policy"] != new["policy"]:
            errors.append({"query_id": case["id"], "error": "eligibility_or_configuration_changed"})
        if case["expect_same"] and not same:
            errors.append({"query_id": case["id"], "error": "bypass_changed_ranking"})
        if old["exhausted"] and new["exhausted"] and set(old["ids"]) != set(new["ids"]):
            errors.append({"query_id": case["id"], "error": "eligible_set_changed"})
        comparisons.append(
            {
                "query_id": case["id"],
                "ranking_equal": same,
                "item_total": new["item_total"],
                "bypass_control": case["expect_same"],
            }
        )
    summary = {
        "queries": len(cases),
        "records": sum(map(len, records.values())),
        "comparisons": comparisons,
        "errors": errors,
        "judgments": "unreviewed",
    }
    write_json(args.output / "summary.json", summary, private=True, initial=True)
    if errors:
        raise RuntimeError("Paired ranking controls failed; inspect private evidence")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline-api", required=True)
    parser.add_argument("--candidate-api", required=True)
    print(json.dumps(run(parser.parse_args()), ensure_ascii=False))


if __name__ == "__main__":
    main()
