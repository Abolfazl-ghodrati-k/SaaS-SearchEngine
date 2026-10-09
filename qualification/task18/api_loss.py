"""Actual API replica loss with rich serving parity and surviving canonical writes."""

import json
import time
from contextlib import ExitStack
from pathlib import Path

import httpx
import pytest
from fixture_resources import fixture_resource
from test_acceptance import body, setup
from test_indexing import indexing
from test_projection import projection
from test_rich_profile_search import rich


def main():
    with ExitStack() as resources:
        f = resources.enter_context(fixture_resource(setup))
        f = resources.enter_context(fixture_resource(projection, f))
        f = resources.enter_context(fixture_resource(indexing, f))
        patch = pytest.MonkeyPatch()
        resources.callback(patch.undo)
        rich(f, patch)
        gateway = resources.enter_context(
            httpx.Client(base_url="http://qualification-gateway:8018", timeout=10, trust_env=False)
        )
        surviving = resources.enter_context(
            httpx.Client(
                base_url="http://search-platform-qualification-api-2:8000",
                timeout=10,
                trust_env=False,
            )
        )
        headers = {"Authorization": "Bearer " + f["tokens"][0]}
        query = {
            "q": "shared",
            "size": 4,
            "currency": "USD",
            "amount_scale": 2,
            "filters": [{"field": "stock", "operator": "equals", "value": "in_stock"}],
            "sort": {"field": "price", "direction": "asc"},
            "facets": ["seller", "price"],
        }
        expected = gateway.post("/v1/search", json=query, headers=headers)
        assert expected.status_code == 200, expected.text
        baseline = expected.json()
        print("API_REPLICA_LOSS_READY", flush=True)
        input()
        began = time.perf_counter()
        for _ in range(100):
            response = gateway.post("/v1/search", json=query, headers=headers)
            assert response.status_code == 200 and response.json() == baseline, response.text
        value = body(
            event_id="api-loss-retry",
            entity={"type": "item", "id": "api-loss-owned"},
            payload={"title": "API loss durability"},
        )
        accepted = surviving.post("/v1/canonical/mutations", json=value, headers=headers)
        assert accepted.status_code == 202, accepted.text
        receipt = accepted.json()["receipt_id"]
        retry = surviving.post("/v1/canonical/mutations", json=value, headers=headers)
        assert retry.status_code == 200 and retry.json()["receipt_id"] == receipt
        unavailable = gateway.post(
            "/v1/search", json=query, headers={"Authorization": "Bearer invalid"}
        )
        assert unavailable.status_code == 401
        loss_seconds = time.perf_counter() - began
        print("API_REDUNDANCY_RESTORE_READY", flush=True)
        input()
        for _ in range(20):
            response = gateway.post("/v1/search", json=query, headers=headers)
            assert response.status_code == 200 and response.json() == baseline, response.text
        result = {
            "scope": "actual two local Docker API replicas; not independent physical zones",
            "rich_requests_during_loss": 100,
            "errors": 0,
            "loss_phase_seconds": loss_seconds,
            "surviving_canonical_acceptance_exact_retry": True,
            "receipt": receipt,
            "invalid_bearer_rejected": True,
            "restored_redundancy_rich_parity": True,
        }
        Path("/evidence/finish-api-instance-loss.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
