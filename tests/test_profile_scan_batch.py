"""One bounded PIT read must distinguish 1000 complete hits from overflow."""

from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import identity
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search.profile import _scan


@pytest.mark.parametrize("count", [0, 1, 100, 999, 1000, 1001])
def test_bounded_snapshot_preserves_completeness_and_closes_pit(count):
    calls = []
    tenant = "tenant"
    incarnation = str(uuid4())
    hits = [
        {
            "_id": identity(tenant, f"item-{i:04d}"),
            "_source": {
                "tenant_id": tenant,
                "item_id": f"item-{i:04d}",
                "incarnation": incarnation,
                "canonical_revision": 1,
                "projection_revision": 1,
                "projection_hash": "sha256:" + "0" * 64,
                "title": "Item",
            },
            "sort": [f"item-{i:04d}"],
        }
        for i in range(count)
    ]
    shards = {"total": 1, "successful": 1, "failed": 0}

    def request(method, path, **kwargs):
        calls.append((method, path))
        if path == "/index/_search/point_in_time":
            return httpx.Response(200, json={"pit_id": "pit", "_shards": shards})
        if method == "DELETE":
            assert kwargs["json"] == {"pit_id": ["pit"]}
            return httpx.Response(200, json={})
        assert kwargs["json"]["size"] == 1001
        return httpx.Response(
            200, json={"timed_out": False, "_shards": shards, "hits": {"hits": hits}}
        )

    adapter = SimpleNamespace(
        request=request, parse_candidate_payload=OpenSearch.parse_candidate_payload
    )
    if count > 1000:
        with pytest.raises(AcceptanceError) as failure:
            _scan(adapter, "index", {"sort": [{"item_id": "asc"}]}, tenant)
        assert failure.value.error.code == "SEARCH_ADMISSION_LIMIT"
    else:
        result = _scan(adapter, "index", {"sort": [{"item_id": "asc"}]}, tenant)
        assert [hit["item_id"] for hit in result] == [f"item-{i:04d}" for i in range(count)]
    assert calls == [
        ("POST", "/index/_search/point_in_time"),
        ("POST", "/_search"),
        ("DELETE", "/_search/point_in_time"),
    ]
