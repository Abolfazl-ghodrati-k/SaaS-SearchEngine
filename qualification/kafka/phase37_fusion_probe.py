"""Bounded diagnostic only: replay a captured query at its existing PIT.

No serving override, retained document write, secret or request body output.
"""

import copy
import json
import os
import sys
import time
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pilot"))
from common import token
from scalability_queries import ALL_QUERY

from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.main import app
from search_platform.search import indexed


def main():
    state = json.loads(Path("/input/state.json").read_text())
    output = {"diagnostic_only": True, "tenants": []}
    with TestClient(app) as client:
        adapter = app.state.search_engine
        settings = app.state.settings
        original = adapter.request
        for customer in state["customers"]:
            calls = []

            def capture(method, path, **kwargs):
                assert app.state.engine.pool.checkedout() == 0
                response = original(method, path, **kwargs)
                calls.append((method, path, copy.deepcopy(kwargs), response))
                return response

            adapter.request = capture
            headers = {"Authorization": "Bearer " + token(customer)}
            cursor = None
            try:
                response = client.post(
                    "/v1/search",
                    headers=headers,
                    json={
                        "q": ALL_QUERY,
                        "size": 20,
                        "sort": {"field": "identifier", "direction": "asc"},
                        "facets": ["source", "category"],
                    },
                )
                assert response.status_code == 200, response.status_code
                cursor = response.json()["next_cursor"]
                adapter.request = original
                search_calls = [c for c in calls if c[1] == "/_search"]
                hits = next(c for c in search_calls if c[2]["json"]["size"] > 0)
                aggs = [c for c in search_calls if "aggs" in c[2]["json"]]
                assert len(calls) == 4 and len(aggs) == 2
                assert hits[2]["json"]["pit"] == aggs[0][2]["json"]["pit"]
                assert hits[2]["json"]["query"] == aggs[0][2]["json"]["query"]
                fused = {**hits[2]["json"], "aggs": aggs[0][2]["json"]["aggs"]}
                timings = []
                for _ in range(3):
                    start = time.perf_counter()
                    result = indexed._json(adapter, settings, fused)
                    timings.append((time.perf_counter() - start) * 1000)
                    assert result["hits"] == hits[3].json()["hits"]
                    assert result["aggregations"] == aggs[0][3].json()["aggregations"]
                output["tenants"].append(
                    {
                        "tenant": customer["tenant"],
                        "observed_first_page_roles": [
                            "pit_create",
                            "hits_and_exact_total",
                            "initial_facet_batch",
                            "terminal_facet_batch",
                        ],
                        "separate_response_bytes": [len(c[3].content) for c in search_calls],
                        "fused_json_bytes": len(json.dumps(result).encode()),
                        "fused_adapter_ms": timings,
                        "hits_total_and_initial_aggregations_identical": True,
                        "frozen_query_and_pit_identical": True,
                        "terminal_enumeration_still_required": True,
                    }
                )
            finally:
                adapter.request = original
                if cursor:
                    closed = client.post(
                        "/v1/search/cursors/release", headers=headers, json={"cursor": cursor}
                    )
                    assert closed.status_code == 204

        # Exercise the real streaming byte guard with controlled JSON responses.
        # This is a transport boundary counterexample, not a catalog load result.
        cap = min(settings.search_batch_bytes, settings.search_memory_bytes // 64)
        envelope = {"timed_out": False, "_shards": {"total": 1, "successful": 1, "failed": 0}}
        hit_payload = {**envelope, "hits": {"synthetic": "h" * (cap * 3 // 5)}}
        agg_payload = {**envelope, "aggregations": {"synthetic": "a" * (cap * 3 // 5)}}
        fused_payload = {**hit_payload, "aggregations": agg_payload["aggregations"]}
        probe = OpenSearch(settings)
        probe.client.close()
        results = []
        try:
            for payload in (hit_payload, agg_payload, fused_payload):
                raw = json.dumps(payload).encode()
                probe.client = httpx.Client(
                    transport=httpx.MockTransport(lambda request: httpx.Response(200, content=raw)),
                    base_url="http://synthetic.invalid",
                )
                try:
                    indexed._json(probe, settings, {"size": 0})
                    outcome = "accepted"
                except EngineFailure as exc:
                    outcome = str(exc)
                finally:
                    probe.client.close()
                results.append({"response_bytes": len(raw), "outcome": outcome})
        finally:
            probe.close()
        assert [r["outcome"] for r in results] == [
            "accepted",
            "accepted",
            "ENGINE_RESPONSE_BYTE_LIMIT",
        ]
        output["synthetic_response_boundary"] = {"cap_bytes": cap, "responses": results}
        output["decision"] = (
            "Reject unconditional production fusion: it shares previously independent response "
            "byte budgets. Live representative hits/aggregations are compatible, but bounded "
            "retries or eligibility proofs would need a separate failure/deadline contract. "
            "No production candidate retained; no causal latency claim."
        )
    Path(os.environ.get("PHASE37_OUTPUT", "/evidence/fusion-probe.json")).write_text(
        json.dumps(output, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
