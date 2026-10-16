"""Bounded adaptive traversal never mistakes a filled page for exact totals."""

from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import identity
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.candidates import CandidatePages
from search_platform.search.exact_snapshot import decode, token


def settings(**changes):
    return Settings(database_url="postgresql://unused", auth_signing_key="a" * 32, **changes)


def reader(count, **changes):
    tenant = "tenant"
    incarnation = str(uuid4())
    calls = []
    shards = {"total": 1, "successful": 1, "failed": 0}

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        if path == "/index/_search/point_in_time":
            return httpx.Response(200, json={"pit_id": "pit", "_shards": shards})
        if method == "DELETE":
            return httpx.Response(200, json={})
        query = kwargs["json"]
        after = query.get("search_after")
        start = int(after[0].split("-")[1]) + 1 if after else 0
        hits = [
            {
                "_id": identity(tenant, f"item-{i:06d}"),
                "sort": [f"item-{i:06d}"],
                "_source": {
                    "tenant_id": tenant,
                    "item_id": f"item-{i:06d}",
                    "incarnation": incarnation,
                    "canonical_revision": 1,
                    "projection_revision": 1,
                    "projection_hash": "sha256:" + "0" * 64,
                    "title": "Item",
                },
            }
            for i in range(start, min(count, start + query["size"]))
        ]
        return httpx.Response(
            200, json={"timed_out": False, "_shards": shards, "hits": {"hits": hits}}
        )

    adapter = SimpleNamespace(
        request=request, parse_candidate_payload=OpenSearch.parse_candidate_payload
    )
    return CandidatePages(
        adapter,
        "index",
        {"sort": [{"item_id": "asc"}]},
        tenant,
        settings(**changes),
        50,
        rich=False,
    ), calls


@pytest.mark.parametrize("count", [0, 50, 1000, 5000, 10000, 50000])
@pytest.mark.parametrize("batch", [50, 100, 250, 500, 1000])
def test_complete_scan_exact_cardinalities_and_bounded_batches(count, batch):
    pages, calls = reader(count, search_candidate_batch_max=batch)
    identifiers = []
    for hits in pages:
        identifiers.extend(h["item_id"] for h in hits)
        pages.observe(len(hits), len(hits))
    assert len(identifiers) == count == len(set(identifiers))
    assert identifiers == sorted(identifiers)
    assert all(c[2]["json"]["size"] <= batch for c in calls if c[1] == "/_search")
    assert calls[-1][0] == "DELETE"
    if count >= 50:
        assert pages.page_fill_candidates == 50


def test_rejections_adapt_next_batch_to_fill_page_but_global_scan_continues():
    pages, calls = reader(1000)
    batches = []
    for hits in pages:
        batches.append(len(hits))
        # 20% canonically eligible; this is feedback, not a new engine authority.
        pages.observe(len(hits) // 5, len(hits) // 5)
    assert batches[:3] == [50, 200, 500]
    assert pages.page_fill_candidates == 250
    assert pages.fetched == 1000
    assert calls[-1][0] == "DELETE"


def test_page_only_diagnostic_can_close_pit_without_fetching_global_results():
    pages, calls = reader(50000)
    with closing(iter(pages)) as iterator:
        hits = next(iterator)
        pages.observe(50, 50)
    assert len(hits) == pages.fetched == 50
    assert len([c for c in calls if c[1] == "/_search"]) == 1
    assert calls[-1][0] == "DELETE"


def test_overflow_is_clear_and_pit_is_closed():
    pages, calls = reader(5000, search_candidate_limit=1001)
    with pytest.raises(AcceptanceError) as failure:
        for hits in pages:
            pages.observe(len(hits), len(hits))
    assert failure.value.error.code == "SEARCH_ADMISSION_LIMIT"
    assert calls[-1][0] == "DELETE"


def test_consumer_failure_closes_pit():
    pages, calls = reader(5000)
    with pytest.raises(RuntimeError):
        with closing(iter(pages)) as iterator:
            next(iterator)
            raise RuntimeError("proof failure")
    assert calls[-1][0] == "DELETE"


@pytest.mark.parametrize("position", [1, 50, 1000, 5000, 10000, 50000, 999999])
def test_v2_cursor_supports_large_positions_and_rejects_tampering(position):
    import secrets

    nonce = secrets.token_urlsafe(32)
    configured = settings()
    value = token(nonce, position, configured)
    assert len(value) <= 128
    assert decode(value, configured)[1:] == (position, nonce)
    with pytest.raises(AcceptanceError):
        decode(value[:-1] + ("a" if value[-1] != "a" else "b"), configured)


def test_repeated_engine_page_fails_closed():
    pages, calls = reader(5000)
    adapter = pages.adapter
    original = adapter.request

    def repeated(method, path, **kwargs):
        if path == "/_search":
            kwargs["json"].pop("search_after", None)
        return original(method, path, **kwargs)

    adapter.request = repeated
    with pytest.raises(EngineFailure):
        for hits in pages:
            pages.observe(len(hits), len(hits))
    assert calls[-1][0] == "DELETE"


def test_pit_date_math_is_frozen_without_changing_lexical_query():
    from search_platform.search.candidates import freeze_time

    body = {
        "query": {"match": {"title": {"query": "now"}}},
        "filter": [{"range": {"offers.valid_until": {"gt": "now"}}}],
    }
    frozen = freeze_time(body, "2026-10-09T10:00:00+00:00")
    assert frozen["query"] == body["query"]
    assert frozen["filter"][0]["range"]["offers.valid_until"]["gt"] == "2026-10-09T10:00:00+00:00"
    assert body["filter"][0]["range"]["offers.valid_until"]["gt"] == "now"


def test_byte_exhaustion_retries_smaller_batches_at_same_boundary():
    pages, calls = reader(2000, search_candidate_batch_max=1000)
    original = pages.adapter.request
    attempted = []

    def bounded(method, path, **kwargs):
        if path == "/_search":
            query = kwargs["json"]
            attempted.append((query.get("search_after"), query["size"]))
            if query["size"] > 250:
                raise EngineFailure("ENGINE_RESPONSE_BYTE_LIMIT")
        return original(method, path, **kwargs)

    pages.adapter.request = bounded
    for hits in pages:
        pages.observe(len(hits), len(hits))
    assert pages.fetched == 2000
    assert attempted[1:4] == [
        (["item-000049"], 1000),
        (["item-000049"], 500),
        (["item-000049"], 250),
    ]
    assert calls[-1][0] == "DELETE"


def test_single_candidate_over_byte_budget_fails_clearly_and_closes_pit():
    pages, calls = reader(10)
    original = pages.adapter.request

    def bounded(method, path, **kwargs):
        if path == "/_search":
            raise EngineFailure("ENGINE_RESPONSE_BYTE_LIMIT")
        return original(method, path, **kwargs)

    pages.adapter.request = bounded
    with pytest.raises(EngineFailure) as failure:
        list(pages)
    assert failure.value.code == "ENGINE_RESPONSE_BYTE_LIMIT"
    assert calls[-1][0] == "DELETE"
