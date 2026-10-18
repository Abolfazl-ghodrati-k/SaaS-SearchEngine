"""Exact indexed group representatives, bounded continuation and live replay."""

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_profile_search import search
from test_projection import projection as projection
from test_rich_profile_search import rich

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import identity
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search import indexed


def settings(**changes):
    return Settings(
        database_url="postgresql+psycopg://unused", auth_signing_key="x" * 32, **changes
    )


def engine_reader(monkeypatch, group_sequence, *, descending=False):
    incarnation = str(uuid4())
    documents = [
        {
            "_id": identity("tenant", f"item-{number:06d}"),
            "sort": [f"item-{number:06d}"],
            "_source": {
                "tenant_id": "tenant",
                "item_id": f"item-{number:06d}",
                "incarnation": incarnation,
                "canonical_revision": 1,
                "projection_revision": 1,
                "projection_hash": "sha256:" + "0" * 64,
                "title": "Shared",
                "group_key": key,
            },
        }
        for number, key in enumerate(group_sequence)
    ]
    if descending:
        documents.reverse()
    calls = []

    def request(adapter, config, query):
        calls.append(query)
        excluded = set()
        for clause in query["query"]["bool"].get("must_not", []):
            excluded.update(clause.get("terms", {}).get("group_key", []))
        after = query.get("search_after")
        filtered = [
            d
            for d in documents
            if d["_source"]["group_key"] not in excluded
            and (
                after is None
                or (d["sort"][0] < after[0] if descending else d["sort"][0] > after[0])
            )
        ]
        return {
            "timed_out": False,
            "_shards": {"total": 1, "successful": 1, "failed": 0},
            "hits": {"hits": filtered[: query["size"]]},
        }

    monkeypatch.setattr(indexed, "_json", request)
    body = {
        "query": {"bool": {"filter": [{"term": {"tenant_id": "tenant"}}]}},
        "sort": [{"item_id": "desc" if descending else "asc"}],
    }
    return (
        SimpleNamespace(parse_candidate_payload=OpenSearch.parse_candidate_payload),
        body,
        calls,
        documents,
    )


@pytest.mark.parametrize("descending", [False, True])
def test_grouped_pages_match_global_first_ranked_representatives_and_replay(
    monkeypatch, descending
):
    sequence = [f"group-{n % 11}" for n in range(73)]
    adapter, body, calls, documents = engine_reader(monkeypatch, sequence, descending=descending)
    expected = list(dict.fromkeys(d["_source"]["group_key"] for d in documents))
    previous = []
    identifiers = []
    after = None
    for _ in range(20):
        query = {**body, "pit": {"id": "same-snapshot"}, "_source": []}
        hits = indexed._group_page(adapter, settings(), query, body, "tenant", 3, after, previous)
        replay = indexed._group_page(adapter, settings(), query, body, "tenant", 3, after, previous)
        assert replay == hits
        for hit in hits[:3]:
            key = hit["group_key"]
            assert key not in previous
            representative = next(d for d in documents if d["_source"]["group_key"] == key)
            assert hit["item_id"] == representative["_source"]["item_id"]
            previous.append(key)
            identifiers.append(hit["item_id"])
        if len(hits) <= 3:
            break
        after = hits[2]["order"]
    else:
        pytest.fail("group traversal did not terminate")
    assert previous == expected
    assert len(identifiers) == len(set(identifiers)) == 11
    assert all(call["pit"] == {"id": "same-snapshot"} and call["size"] == 4 for call in calls)


def test_large_duplicate_groups_do_not_require_full_match_scans(monkeypatch):
    sequence = ["one"] * 10000 + ["two"] * 10000 + ["three"] * 10000
    adapter, body, calls, _ = engine_reader(monkeypatch, sequence)
    hits = indexed._group_page(adapter, settings(), body, body, "tenant", 2, None, [])
    assert [hit["group_key"] for hit in hits] == ["one", "two", "three"]
    assert len(calls) == 3
    assert sum(call["size"] for call in calls) == 9
    assert calls[-1]["query"]["bool"]["must_not"] == [{"terms": {"group_key": ["one", "two"]}}]


def test_group_exclusion_query_byte_limit_is_explicit():
    with pytest.raises(AcceptanceError) as failure:
        indexed._group_budget(["k" * 256] * 500, settings(search_batch_bytes=65536))
    assert failure.value.error.code == "SEARCH_GROUP_LIMIT"


def group_payload(buckets, total, after=None):
    values = {"buckets": [{"key": {"group": key}, "doc_count": count} for key, count in buckets]}
    if after is not None:
        values["after_key"] = {"group": after}
    return {
        "hits": {"total": {"relation": "eq", "value": total}},
        "aggregations": {"groups": values, "missing_group": {"doc_count": 0}},
    }


def test_group_count_enumerates_exact_buckets_instead_of_cardinality(monkeypatch):
    responses = iter([group_payload([("a", 7), ("b", 3)], 11, "b"), group_payload([("c", 1)], 11)])
    calls = []
    monkeypatch.setattr(indexed, "_json", lambda *a: calls.append(a[-1]) or next(responses))
    assert indexed._group_totals(Mock(), settings(), {"query": {"match_all": {}}}, "pit") == (11, 3)
    assert calls[1]["aggs"]["groups"]["composite"]["after"] == {"group": "b"}
    assert "cardinality" not in repr(calls)
    assert all(call["size"] == 0 and call["pit"] == {"id": "pit"} for call in calls)


@pytest.mark.parametrize("corruption", ["missing", "duplicate", "incomplete", "approximate"])
def test_group_count_rejects_inexact_or_inconsistent_evidence(monkeypatch, corruption):
    payload = group_payload([("a", 1), ("b", 1)], 2)
    if corruption == "missing":
        payload["aggregations"]["missing_group"]["doc_count"] = 1
    elif corruption == "duplicate":
        payload["aggregations"]["groups"]["buckets"][1]["key"]["group"] = "a"
    elif corruption == "incomplete":
        payload["hits"]["total"]["value"] = 3
    else:
        payload["hits"]["total"]["relation"] = "gte"
    monkeypatch.setattr(indexed, "_json", lambda *a: payload)
    with pytest.raises(EngineFailure):
        indexed._group_totals(Mock(), settings(), {"query": {}}, "pit")


def test_expanded_signed_page_boundary_supports_50k_catalogs():
    value = indexed.token("a" * 22, 100000, settings())
    assert len(value) <= 128
    assert indexed.decode(value, settings())[1] == 100000
    with pytest.raises(AcceptanceError):
        indexed.decode(indexed.token("a" * 22, 100001, settings()), settings())


def test_live_grouped_pit_replay_facets_and_owner(indexing, monkeypatch):
    rich(indexing, monkeypatch)
    indexing["client"].app.state.settings.search_indexed_enabled = True
    query = {
        "q": "shared",
        "size": 1,
        "grouping": "canonical_group",
        "facets": ["brand"],
        "sort": {"field": "identifier", "direction": "asc"},
    }
    response = search(indexing, query)
    assert response.status_code == 200, response.text
    first = response.json()
    assert first["item_total"] == 3 and first["group_total"] == 2
    assert first["facets"]["brand"] == [{"value": "brand", "count": 2}]
    continuation = {**query, "cursor": first["next_cursor"]}
    second = search(indexing, continuation)
    assert second.status_code == 200, second.text
    assert second.json()["next_cursor"] is None
    assert second.json()["item_total"] == 3 and second.json()["group_total"] == 2
    assert [item["item_id"] for item in first["items"] + second.json()["items"]] == ["a", "shared"]
    assert search(indexing, continuation).json() == second.json()
    assert search(indexing, continuation, token=indexing["other"]).status_code == 400
