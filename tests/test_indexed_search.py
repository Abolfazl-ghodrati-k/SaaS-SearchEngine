"""Snapshot cursor and aggregation boundaries without canonical product reads."""

from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from pydantic import SecretStr

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.search.indexed import _facets, _json, decode, facet_aggregation, token


def settings():
    return Settings(database_url="postgresql+psycopg://unused", auth_signing_key="x" * 32)


def test_small_signed_cursor_validates_page_and_signature():
    value = token("a" * 22, 1000, settings())
    assert len(value) <= 128
    assert decode(value, settings())[1:] == (1000, "a" * 22)
    for corrupt in (
        value + "x",
        value[:-1],
        token("a" * 22, 100001, settings()),
        token("b" * 22, 0, settings()),
    ):
        with pytest.raises(AcceptanceError):
            decode(corrupt, settings())
    with pytest.raises(AcceptanceError):
        decode(value, settings().model_copy(update={"auth_signing_key": SecretStr("foreign" * 8)}))


def test_nested_facet_counts_root_items_instead_of_offer_documents():
    value = facet_aggregation(
        SimpleNamespace(path="offers.seller_id"), [{"term": {"offers.eligible": True}}]
    )
    assert value["nested"] == {"path": "offers"}
    eligible = value["aggs"]["eligible"]
    assert eligible["filter"]["bool"]["filter"] == [{"term": {"offers.eligible": True}}]
    assert eligible["aggs"]["values"]["aggs"] == {"items": {"reverse_nested": {}}}


@pytest.mark.parametrize("failure", ["shard", "timeout", "invalid_json"])
def test_partial_search_cannot_be_returned(failure):
    payload = {
        "timed_out": failure == "timeout",
        "_shards": {
            "total": 2,
            "successful": 1 if failure == "shard" else 2,
            "failed": 1 if failure == "shard" else 0,
        },
    }
    adapter = Mock()
    adapter.request.return_value = httpx.Response(
        200,
        content=b"invalid" if failure == "invalid_json" else None,
        json=None if failure == "invalid_json" else payload,
    )
    with pytest.raises(EngineFailure):
        _json(adapter, settings(), {"size": 1})


def test_exact_facet_paginates_buckets_and_honestly_marks_truncation(monkeypatch):
    import search_platform.search.indexed as indexed

    monkeypatch.setattr(indexed, "clauses", lambda *a: ([], []))
    responses = iter(
        [
            {
                "aggregations": {
                    "facet": {
                        "values": {
                            "buckets": [{"key": {"value": "a"}, "doc_count": 2}],
                            "after_key": {"value": "a"},
                        }
                    }
                }
            },
            {
                "aggregations": {
                    "facet": {"values": {"buckets": [{"key": {"value": "b"}, "doc_count": 3}]}}
                }
            },
        ]
    )
    calls = []
    monkeypatch.setattr(indexed, "_json", lambda *a: calls.append(a[-1]) or next(responses))
    artifact = SimpleNamespace(
        facet_contract=[SimpleNamespace(name="brand", path="brand_id", bucket_limit=1)]
    )
    facets, metadata = _facets(
        Mock(),
        settings(),
        artifact,
        ProfileSearchRequest(q="match", facets=["brand"]),
        {"query": {"match_all": {}}},
        "pit",
        "2026-10-17T00:00:00Z",
    )
    assert [(b.value, b.count) for b in facets["brand"]] == [("b", 3)]
    assert metadata["brand"].scope == "indexed_pit_matches"
    assert metadata["brand"].complete is False
    assert calls[1]["aggs"]["facet"]["aggs"]["values"]["composite"]["after"] == {"value": "a"}


def test_batched_facets_keep_independent_continuations_and_reverse_nested_counts(monkeypatch):
    import search_platform.search.indexed as indexed

    monkeypatch.setattr(indexed, "clauses", lambda *args: ([], []))
    calls = []
    responses = iter(
        [
            {
                "aggregations": {
                    "facet_0": {
                        "values": {
                            "buckets": [{"key": {"value": "a"}, "doc_count": 2}],
                            "after_key": {"value": "a"},
                        }
                    },
                    "facet_1": {
                        "eligible": {
                            "values": {
                                "buckets": [
                                    {
                                        "key": {"value": "seller"},
                                        "doc_count": 9,
                                        "items": {"doc_count": 3},
                                    }
                                ]
                            }
                        }
                    },
                }
            },
            {
                "aggregations": {
                    "facet": {"values": {"buckets": [{"key": {"value": "b"}, "doc_count": 4}]}}
                }
            },
        ]
    )

    def fetch(*args):
        calls.append(args[-1])
        return next(responses)

    monkeypatch.setattr(indexed, "_json", fetch)
    artifact = SimpleNamespace(
        facet_contract=[
            SimpleNamespace(name="brand", path="brand_id", bucket_limit=10),
            SimpleNamespace(name="seller", path="offers.seller_id", bucket_limit=10),
        ]
    )
    facets, metadata = _facets(
        Mock(),
        settings(),
        artifact,
        ProfileSearchRequest(q="shared", facets=["seller", "brand"]),
        {"query": {"match_all": {}}},
        "same-pit",
        "2026-10-18T00:00:00Z",
    )
    assert [(v.value, v.count) for v in facets["brand"]] == [("b", 4), ("a", 2)]
    assert [(v.value, v.count) for v in facets["seller"]] == [("seller", 3)]
    assert all(v.complete for v in metadata.values())
    assert len(calls) == 2 and all(c["pit"] == {"id": "same-pit"} for c in calls)
    assert len(calls[0]["aggs"]) == 2 and len(calls[1]["aggs"]) == 1
    assert calls[1]["aggs"]["facet"]["aggs"]["values"]["composite"]["after"] == {"value": "a"}


def test_facet_batch_resource_bound_is_four_and_invalid_sibling_is_atomic(monkeypatch):
    import search_platform.search.indexed as indexed

    monkeypatch.setattr(indexed, "clauses", lambda *args: ([], []))
    calls = []

    def fetch(*args):
        body = args[-1]
        calls.append(body)
        return {"aggregations": {name: {"values": {"buckets": []}} for name in body["aggs"]}}

    monkeypatch.setattr(indexed, "_json", fetch)
    names = [f"facet{n}" for n in range(16)]
    artifact = SimpleNamespace(
        facet_contract=[
            SimpleNamespace(name=name, path="brand_id", bucket_limit=10) for name in names
        ]
    )
    facets, metadata = _facets(
        Mock(),
        settings(),
        artifact,
        ProfileSearchRequest(q="shared", facets=names),
        {"query": {"match_all": {}}},
        "pit",
        "2026-10-18T00:00:00Z",
    )
    assert set(facets) == set(names) and all(v.complete for v in metadata.values())
    assert len(calls) == 4 and all(len(body["aggs"]) == 4 for body in calls)
    monkeypatch.setattr(
        indexed,
        "_json",
        lambda *args: {"aggregations": {"facet_0": {"values": {"buckets": []}}, "facet_1": {}}},
    )
    with pytest.raises(EngineFailure, match="ENGINE_AGGREGATION_INVALID"):
        _facets(
            Mock(),
            settings(),
            artifact,
            ProfileSearchRequest(q="shared", facets=names[:2]),
            {"query": {"match_all": {}}},
            "pit",
            "2026-10-18T00:00:00Z",
        )
