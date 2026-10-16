"""Canonical rich evidence must distinguish JSON numeric and boolean types."""

import copy

import httpx
import pytest
import test_rich_profile_search as rich
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_profile_search import search
from test_projection import projection as projection


@pytest.mark.parametrize("scalable", [False, True])
@pytest.mark.parametrize(
    "field,cast", [("eligible", int), ("price_amount", float), ("source_priority", bool)]
)
def test_engine_numeric_type_aliases_cannot_change_canonical_facets(
    indexing, monkeypatch, scalable, field, cast
):
    f = indexing
    rich.rich(f, monkeypatch)
    monkeypatch.setattr(f["client"].app.state.settings, "search_scalable_enabled", scalable)
    query = {
        "q": "shared",
        "size": 4,
        "currency": "USD",
        "amount_scale": 2,
        "facets": ["eligible", "price"],
    }
    baseline = search(f, query)
    assert baseline.status_code == 200, baseline.text
    assert baseline.json()["item_total"] > 0
    adapter = f["client"].app.state.search_engine
    original = adapter.request

    def forged(method, path, **kwargs):
        response = original(method, path, **kwargs)
        if method == "POST" and path == "/_search" and response.status_code == 200:
            value = copy.deepcopy(response.json())
            for hit in value["hits"]["hits"]:
                source = hit["_source"]
                if field == "source_priority":
                    source[field] = cast(source[field])
                else:
                    for offer in source["offers"]:
                        offer[field] = cast(offer[field])
            return httpx.Response(200, json=value)
        return response

    monkeypatch.setattr(adapter, "request", forged)
    response = search(f, query)
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["items"] == [] and value["item_total"] == 0, value
    assert all(buckets == [] for buckets in value["facets"].values()), value
