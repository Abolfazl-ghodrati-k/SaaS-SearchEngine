"""Candidate decoding preserves numeric identity and deterministic sort values."""

import math

import httpx
import pytest
from test_adaptive_candidates import reader

from search_platform.infrastructure.opensearch import EngineFailure


def test_decoded_rich_candidates_preserve_types_unicode_and_exact_sort_values():
    pages, calls = reader(3)
    pages.rich = True
    pages.body["sort"] = [{"_score": "desc"}, {"item_id": "asc"}]
    original = pages.adapter.request
    scores = [1.2345678901234567, 2.2250738585072014e-308, -0.0]

    def response(method, path, **kwargs):
        value = original(method, path, **kwargs)
        if path != "/_search":
            return value
        payload = value.json()
        for raw, score in zip(payload["hits"]["hits"], scores, strict=True):
            raw["sort"] = [score, raw["_source"]["item_id"]]
            raw["_source"].update(
                title="فارسی نیم\u200cفاصله\n۱۲۳",
                canonical_revision=9223372036854775807,
                projection_revision=9223372036854775807,
                source_priority=0,
                catalog_dependencies=[],
                offers=[{"eligible": True, "price_amount": 9007199254740993}],
            )
        return httpx.Response(200, json=payload)

    pages.adapter.request = response
    hits = [hit for batch in pages for hit in batch]
    assert [hit["order"][0].hex() for hit in hits] == [score.hex() for score in scores]
    for hit in hits:
        assert hit["title"] == "فارسی نیم\u200cفاصله\n۱۲۳"
        assert type(hit["canonical_revision"]) is int
        assert hit["canonical_revision"] == 9223372036854775807
        assert type(hit["offers"][0]["price_amount"]) is int
        assert hit["offers"][0]["price_amount"] == 9007199254740993
        assert type(hit["offers"][0]["eligible"]) is bool
    assert math.copysign(1, hits[-1]["order"][0]) == -1
    assert calls[-1][0] == "DELETE"


@pytest.mark.parametrize("payload", [b'{"hits":', b"NaN", b"Infinity", b"[]"])
def test_invalid_decoding_fails_before_candidates_and_closes_pit(payload):
    pages, calls = reader(3)
    original = pages.adapter.request

    def response(method, path, **kwargs):
        if path == "/_search":
            calls.append((method, path, kwargs))
            return httpx.Response(200, content=payload)
        return original(method, path, **kwargs)

    pages.adapter.request = response
    with pytest.raises(EngineFailure) as failure:
        list(pages)
    assert failure.value.code == "ENGINE_SEARCH_RESPONSE_INVALID"
    assert pages.fetched == 0
    assert calls[-1][0] == "DELETE"
