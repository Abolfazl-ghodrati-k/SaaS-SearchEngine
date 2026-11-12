"""Full-source comparison at the existing parser/selection boundary."""

from copy import deepcopy
from datetime import UTC, datetime
from uuid import UUID

import pytest

from search_platform.catalog.projection import OFFER_TYPES, OFFER_TYPES_V1, ROOT_TYPES
from search_platform.configuration.lexical_registry import normalize
from search_platform.configuration.lexical_registry_compilation import compile_registry
from search_platform.contracts.lexical_registry import LexicalRegistryCandidate
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.indexing.document import identity
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.catalog_profile import qualifying_offers
from search_platform.search.indexed_fields import hit_fields
from search_platform.search.profile import _parse_page, compile_query
from search_platform.search.scalable import selected_offer

NOW = datetime(2026, 10, 21, tzinfo=UTC)
LATER = "2099-01-01T00:00:00Z"
PAST = "2020-01-01T00:00:00Z"
BASE = [
    "tenant_id",
    "item_id",
    "incarnation",
    "canonical_revision",
    "projection_revision",
    "projection_hash",
    "title",
]


def artifact(schema="catalog-index-v2"):
    fields = [{"name": "title", "path": "title", "type": "text", "searchable": True}]
    if schema != "title-index-v1":
        paths = {"group": ("group_id", "keyword"), "brand": ("brand_id", "keyword")}
        paths.update(
            {
                k: ("offers." + k, v)
                for k, v in (OFFER_TYPES if schema.endswith("v2") else OFFER_TYPES_V1).items()
                if v != "date" and k != "incarnation"
            }
        )
        paths["identifier"] = ("item_id", "keyword")
        if schema.endswith("v2"):
            paths["color"] = ("attributes.value_ids", "keyword")
            paths["views"] = ("views", "long")
        fields.extend(
            {
                "name": name,
                "path": path,
                "type": kind,
                "filterable": True,
                "sortable": True,
                "facetable": True,
                **({"attribute_key": "color"} if name == "color" else {}),
            }
            for name, (path, kind) in paths.items()
        )
    candidate = LexicalRegistryCandidate(
        schema_version="1.0", registry_id="compact", revision=1, fields=fields
    )
    result = compile_registry(normalize(candidate), "1.1")
    assert result.index_contract.schema_version == schema
    return result


def full_fields(compiled, request):
    return BASE + (
        list(ROOT_TYPES) + ["offers", "attributes", "catalog_dependencies"]
        if compiled.index_contract.schema_version.startswith("catalog-index-")
        else []
    )


def source_fields(source, fields):
    """Offline reference for simple includes; real OpenSearch parity is separate."""
    roots = {k: deepcopy(v) for k, v in source.items() if k in fields}
    leaves = {p[7:] for p in fields if p.startswith("offers.")}
    if leaves and "offers" in source:
        roots["offers"] = [
            {k: deepcopy(v) for k, v in offer.items() if k in leaves} for offer in source["offers"]
        ]
    return roots


def document(item="a", schema="catalog-index-v2", count=64):
    source = {
        "tenant_id": "tenant",
        "item_id": item,
        "incarnation": str(UUID(int=1)),
        "canonical_revision": 1,
        "projection_revision": 1,
        "projection_hash": "sha256:" + "0" * 64,
        "title": "shared synthetic",
        "group_key": "group-a",
        "brand_id": "brand",
        "source_id": "second-source",
        "description": "synthetic " * 800,
        "attributes": [{"key": "color", "kind": "categorical", "value_ids": ["red", "blue"]}],
        "catalog_dependencies": [{"id": "synthetic", "head": 1}],
        "offers": [
            {
                "offer_id": f"offer-{count - n:03}",
                "eligible": True,
                "valid_until": LATER,
                "currency": "USD",
                "amount_scale": 2,
                "price_amount": 100,
                "seller_id": "seller",
                "stock_state": "in_stock",
                "stock_verified_until": LATER,
                "commercial_verified_until": LATER,
                "commercial_valid_from": None,
                "service_area_ids": ["z", "a", "other"],
                "payment_methods": ["card", "cash"],
            }
            for n in range(count)
        ],
    }
    if schema == "catalog-index-v1":
        source.pop("description")
        source.pop("attributes")
        for offer in source["offers"]:
            for key in set(offer) - set(OFFER_TYPES_V1):
                del offer[key]
    if schema == "title-index-v1":
        source = {k: v for k, v in source.items() if k in BASE}
    return source


def payload(source, order=None):
    return {
        "timed_out": False,
        "_shards": {"total": 1, "successful": 1, "failed": 0},
        "hits": {
            "total": {"value": 1, "relation": "eq"},
            "hits": [
                {
                    "_id": identity(source["tenant_id"], source["item_id"]),
                    "_source": source,
                    "sort": order or [1.0, source["item_id"]],
                }
            ],
        },
    }


def winner(source, compiled, request):
    definition = next(
        (f for f in compiled.sort_contract.fields if request.sort and f.name == request.sort.field),
        None,
    )
    return selected_offer(
        source, qualifying_offers(source, compiled, request, NOW), definition, request
    )


@pytest.mark.parametrize("schema", ["title-index-v1", "catalog-index-v1", "catalog-index-v2"])
def test_full_and_compact_preserve_identity_raw_sort_and_last_offer_winner(schema):
    compiled = artifact(schema)
    request = ProfileSearchRequest(q="shared")
    body, _, _ = compile_query(compiled, request, "tenant")
    original = document(schema=schema)
    parsed = []
    for fields in (full_fields(compiled, request), hit_fields(compiled, request)):
        parsed.append(
            _parse_page(
                OpenSearch,
                payload(source_fields(original, fields)),
                body,
                "tenant",
                2,
                rich=schema != "title-index-v1",
            )[0]
        )
    assert [{k: h[k] for k in BASE + ["order"]} for h in parsed][0] == {
        k: parsed[1][k] for k in BASE + ["order"]
    }
    assert (
        winner(parsed[0], compiled, request)
        == winner(parsed[1], compiled, request)
        == (None if schema == "title-index-v1" else "offer-001")
    )
    assert original == document(schema=schema)


@pytest.mark.parametrize("direction", ["asc", "desc"])
@pytest.mark.parametrize("leaf", ["price_amount", "service_area_ids", "payment_methods"])
@pytest.mark.parametrize("shape", ["ties", "missing", "null", "empty", "multivalue"])
def test_sparse_sort_and_complete_arrays_match_full_source(direction, leaf, shape):
    compiled = artifact()
    request = ProfileSearchRequest(
        q="shared", currency="USD", amount_scale=2, sort={"field": leaf, "direction": direction}
    )
    source = document()
    for offer in source["offers"]:
        if shape == "missing":
            offer.pop(leaf)
        elif shape == "null":
            offer[leaf] = None
        elif shape == "empty":
            offer[leaf] = []
        elif shape == "multivalue":
            offer[leaf] = [9, 1, 4] if leaf == "price_amount" else ["z", "a", "m"]
    # 02B separately fixes empty arrays as missing sort values.
    assert (
        winner(source, compiled, request)
        == winner(source_fields(source, hit_fields(compiled, request)), compiled, request)
        == "offer-001"
    )


@pytest.mark.parametrize("schema", ["catalog-index-v1", "catalog-index-v2"])
@pytest.mark.parametrize(
    "condition",
    ["expired", "ineligible", "stock", "currency", "scale", "conjunction", "commercial", "future"],
)
def test_frozen_qualification_and_same_offer_conjunction(schema, condition):
    compiled = artifact(schema)
    request = ProfileSearchRequest(
        q="shared",
        currency="USD",
        amount_scale=2,
        filters=[
            {"field": "stock_state", "operator": "equals", "value": "in_stock"},
            {"field": "price_amount", "operator": "range", "value": {"lte": 100}},
        ],
    )
    source = document(schema=schema, count=2)
    bad = source["offers"][-1]
    key, value = {
        "expired": ("valid_until", NOW.isoformat()),
        "ineligible": ("eligible", False),
        "stock": ("stock_verified_until", NOW.isoformat()),
        "currency": ("currency", "EUR"),
        "scale": ("amount_scale", 3),
        "conjunction": ("price_amount", 101),
        "commercial": ("commercial_verified_until", NOW.isoformat()),
        "future": ("commercial_valid_from", LATER),
    }[condition]
    if schema.endswith("v1") and condition in ("commercial", "future"):
        return
    bad[key] = value
    assert (
        winner(source, compiled, request)
        == winner(source_fields(source, hit_fields(compiled, request)), compiled, request)
        == "offer-002"
    )


@pytest.mark.parametrize("corruption", ["tenant", "id", "revision", "hash", "shards", "sort"])
def test_compact_keeps_strict_shared_identity_shard_and_sort_rejections(corruption):
    compiled = artifact()
    request = ProfileSearchRequest(q="shared")
    body, _, _ = compile_query(compiled, request, "tenant")
    result = payload(source_fields(document(), hit_fields(compiled, request)))
    raw = result["hits"]["hits"][0]
    if corruption == "tenant":
        raw["_source"]["tenant_id"] = "foreign"
    elif corruption == "id":
        raw["_id"] = "wrong"
    elif corruption == "revision":
        raw["_source"]["canonical_revision"] = True
    elif corruption == "hash":
        raw["_source"]["projection_hash"] = "bad"
    elif corruption == "shards":
        result["_shards"]["successful"] = 0
    else:
        raw["sort"] = [float("nan"), "a"]
    with pytest.raises(EngineFailure):
        _parse_page(OpenSearch, result, body, "tenant", 2, rich=True)


def test_every_compiled_offer_filter_retains_its_leaf_and_full_array():
    compiled = artifact()
    source = document(count=2)
    for field in compiled.filter_contract:
        if not field.path.startswith("offers."):
            continue
        request = ProfileSearchRequest(
            q="shared", filters=[{"field": field.name, "operator": "exists", "value": True}]
        )
        compact = source_fields(source, hit_fields(compiled, request))
        assert winner(source, compiled, request) == winner(compact, compiled, request)
        key = field.path[7:]
        for before, after in zip(source["offers"], compact["offers"], strict=True):
            assert (key in before) == (key in after)
            if key in before:
                assert before[key] == after[key]


@pytest.mark.parametrize("direction,amount", [("asc", 1), ("desc", 999)])
def test_unique_price_winner_last_beats_earlier_lexical_offer_id(direction, amount):
    compiled = artifact()
    source = document()
    source["offers"][-1]["offer_id"] = "zz-winner"
    source["offers"][-1]["price_amount"] = amount
    request = ProfileSearchRequest(
        q="shared",
        currency="USD",
        amount_scale=2,
        sort={"field": "price_amount", "direction": direction},
    )
    assert (
        winner(source, compiled, request)
        == winner(source_fields(source, hit_fields(compiled, request)), compiled, request)
        == "zz-winner"
    )


def test_commercial_absent_null_and_stock_exists_keep_original_semantics():
    compiled = artifact()
    source = document(count=2)
    source["offers"][0].pop("commercial_valid_from")
    source["offers"][1]["commercial_valid_from"] = None
    # An exists-only stock predicate does not require stock freshness.
    source["offers"][1]["stock_verified_until"] = PAST
    request = ProfileSearchRequest(
        q="shared", filters=[{"field": "stock_state", "operator": "exists", "value": True}]
    )
    assert (
        winner(source, compiled, request)
        == winner(source_fields(source, hit_fields(compiled, request)), compiled, request)
        == "offer-001"
    )
    source["offers"][1].pop("commercial_verified_until")
    assert (
        winner(source, compiled, request)
        == winner(source_fields(source, hit_fields(compiled, request)), compiled, request)
        == "offer-002"
    )
