"""Empty/null/absent offer sort leaves contribute no values in either direction."""

from types import SimpleNamespace

import pytest
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_projection import projection as projection

from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.search.scalable import selected_offer


@pytest.mark.parametrize("direction", ["asc", "desc"])
@pytest.mark.parametrize("shape", ["empty", "mixed_missing", "real_scalar", "real_list", "ties"])
def test_empty_offer_values(direction, shape):
    offers = [{"offer_id": f"o{i:02}", "quantity": []} for i in range(64)]
    if shape == "mixed_missing":
        offers[2].pop("quantity")
        offers[3]["quantity"] = None
    if shape in ("real_scalar", "real_list", "ties"):
        offers[3]["quantity"] = 4 if shape == "real_scalar" else [4, 9]
        offers[8]["quantity"] = 4 if shape == "real_scalar" else [4, 9]
    request = ProfileSearchRequest(q="shared", sort={"field": "quantity", "direction": direction})
    assert selected_offer(
        {}, list(reversed(offers)), SimpleNamespace(path="offers.quantity"), request
    ) == ("o03" if shape.startswith("real") or shape == "ties" else "o00")


def test_default_root_and_no_qualifying_offers():
    request = ProfileSearchRequest(q="shared")
    offers = [{"offer_id": "b", "quantity": []}, {"offer_id": "a"}]
    assert selected_offer({}, offers, None, request) == "a"
    assert selected_offer({}, offers, SimpleNamespace(path="brand_id"), request) == "a"
    assert selected_offer({}, [], None, request) is None


@pytest.mark.skipif(
    "TEST_ADMIN_URL" not in __import__("os").environ, reason="real dependencies required"
)
def test_real_indexed_200_with_64_empty_arrays_and_full_source(indexing, monkeypatch):
    from copy import deepcopy

    from sqlalchemy import text
    from test_contextual_facet_journeys import call
    from test_extended_rich_profile import extended
    from test_indexed_compact_hits import full_fields

    from search_platform.indexing.document import identity
    from search_platform.search import contextual

    f = indexing
    extended(f, monkeypatch)
    with f["admin"].connect() as c:
        g = (
            c.execute(
                text(
                    "SELECT * FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                ),
                {"t": f["tenants"][0]},
            )
            .mappings()
            .one()
        )
    adapter = f["client"].app.state.search_engine
    path = f"/{g['physical_index']}/_doc/{identity(f['tenants'][0], 'a')}"
    source = adapter.request("GET", path).json()["_source"]
    base = source["offers"][0]
    source["offers"] = [
        {**deepcopy(base), "offer_id": f"offer-{i:03}", "service_area_ids": []}
        for i in range(64, 0, -1)
    ]
    assert adapter.request("PUT", path, json=source).status_code == 200
    adapter.request("POST", f"/{g['physical_index']}/_refresh").raise_for_status()
    candidate = {
        "schema_version": "1.0",
        "revision": 1,
        "compilation_id": g["compilation_id"],
        "compiled_semantic_digest": g["compiled_semantic_digest"],
        "global_facets": [
            {"id": "brand", "field": "brand", "priority": 1, "domain": {"kind": "open_keyword"}}
        ],
        "default_global_facets": ["brand"],
    }
    assert (
        call(
            f,
            "/v1/contextual-facet-policies/revisions",
            {
                "publication_id": "empty-array",
                "candidate": candidate,
                "expected_head_revision": None,
            },
        ).status_code
        == 201
    )
    settings = f["client"].app.state.settings
    monkeypatch.setattr(settings, "search_indexed_enabled", True)
    try:
        for direction in ("asc", "desc"):
            body = {"q": "shared", "sort": {"field": "area", "direction": direction}, "size": 4}
            compact = call(f, "/v2/search", body)
            assert compact.status_code == 200, compact.text
            assert compact.json()["selected_offers"]["a"] == "offer-001"
            with monkeypatch.context() as patch:
                patch.setattr(contextual, "retrieval", lambda a, r, b: (b, full_fields(a, r), 0))
                patch.setattr(
                    contextual,
                    "parse_page",
                    lambda a, p, b, t, s, **kw: __import__(
                        "search_platform.search.profile", fromlist=["_parse_page"]
                    )._parse_page(a, p, b, t, s, rich=True),
                )
                full = call(f, "/v2/search", body)
                assert full.status_code == 200, full.text
                assert (
                    full.json()["items"] == compact.json()["items"]
                    and full.json()["selected_offers"] == compact.json()["selected_offers"]
                )
    finally:
        with f["admin"].begin() as c:
            for table in (
                "indexed_search_session",
                "contextual_facet_policy_head",
                "contextual_facet_policy_revision",
            ):
                c.execute(
                    text(f"DELETE FROM platform.{table} WHERE tenant_id=:t"), {"t": f["tenants"][0]}
                )


@pytest.mark.parametrize("value,present", [(None, False), ([], False), (["a"], True), ("a", True)])
def test_exists_empty_array_matches_indexed_presence(value, present):
    from search_platform.search.catalog_profile import matches

    assert matches(value, "exists", True) is present
    assert matches(value, "exists", False) is not present
