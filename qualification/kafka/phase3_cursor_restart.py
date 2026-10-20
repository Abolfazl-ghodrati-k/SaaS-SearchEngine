"""Public durable cursor survives loss of every API worker; no timed capacity claim."""

import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pilot"))
from common import load_state, token
from scalability_queries import ALL_QUERY, canonical_oracle


def main():
    root = Path("/evidence")
    customer = load_state()["customers"][0]
    rows = sorted(canonical_oracle(customer), key=lambda row: row["item_id"])
    headers = {"Authorization": "Bearer " + token(customer)}
    body = {
        "q": ALL_QUERY,
        "size": 20,
        "sort": {"field": "identifier", "direction": "asc"},
        "facets": ["source", "category"],
    }
    options = {
        "base_url": os.environ["PILOT_BASE_URL"],
        "headers": headers,
        "timeout": 15,
        "trust_env": False,
    }
    counts = Counter(value for row in rows for value in set(row["categories"]))
    facets = {
        "source": [{"value": customer["source"], "count": len(rows)}],
        "category": [
            {"value": k, "count": v}
            for k, v in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
        ],
    }
    cursor = None
    first = None
    result = {
        "scope": "Untimed durable cursor across deliberate loss of all API workers; existing public API only",
        "passed": False,
    }
    try:
        with httpx.Client(**options) as client:
            response = client.post("/v1/search", json=body)
            assert response.status_code == 200, response.status_code
            first = response.json()
            cursor = first["next_cursor"]
            assert cursor and first["facets"] == facets
            assert all(v["complete"] for v in first["facet_metadata"].values())
            assert first["item_total"] == len(rows)
            assert first["items"] == [
                {"item_id": r["item_id"], "title": r["title"]} for r in rows[:20]
            ]
        (root / "cursor-probe-ready.json").write_text(
            json.dumps({"request_id": response.headers.get("x-request-id"), "active_cursor": True})
        )
        deadline = time.monotonic() + 60
        while not (root / "cursor-probe-resume").exists():
            assert time.monotonic() < deadline, "Supervisor replacement handshake timed out"
            time.sleep(0.1)
        with httpx.Client(**options) as client:
            pages = []
            for _ in range(2):
                response = client.post("/v1/search", json={**body, "cursor": cursor})
                assert response.status_code == 200, response.status_code
                page = response.json()
                assert page["items"] == [
                    {"item_id": r["item_id"], "title": r["title"]} for r in rows[20:40]
                ]
                assert page["item_total"] == len(rows) and page["facets"] == facets
                assert all(v["complete"] for v in page["facet_metadata"].values())
                assert all(
                    page[k] == first[k]
                    for k in (
                        "generation_id",
                        "compiled_semantic_digest",
                        "total_scope",
                        "total_relation",
                    )
                )
                pages.append(
                    {
                        k: page[k]
                        for k in ("items", "next_cursor", "facets", "item_total", "generation_id")
                    }
                )
            assert pages[0] == pages[1], "Replay changed after process replacement"
            assert (
                client.post("/v1/search/cursors/release", json={"cursor": cursor}).status_code
                == 204
            )
            cursor = None
        result.update(
            passed=True,
            first_page_correct=True,
            continuation_correct=True,
            replay_deterministic=True,
            facets_exact=True,
            generation_binding_preserved=True,
            explicit_release_correct=True,
        )
    finally:
        if cursor:
            with httpx.Client(**options) as client:
                result["cleanup_status"] = client.post(
                    "/v1/search/cursors/release", json={"cursor": cursor}
                ).status_code
        (root / "cursor-restart-result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
