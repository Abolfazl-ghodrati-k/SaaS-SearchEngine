"""Deterministic policy compiler bounds and real authenticated CAS publication."""

from copy import deepcopy

import pytest
from pydantic import ValidationError
from test_acceptance import setup as setup
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_contextual_facets_live import compiled, policy
from test_indexing import indexing as indexing
from test_projection import projection as projection

from search_platform.configuration.contextual_facets import compile_policy, digest
from search_platform.contracts.contextual_facets import ContextualFacetPolicy
from search_platform.contracts.errors import AcceptanceError


def test_normalization_preserves_value_order_and_canonical_graph():
    a = compiled()
    p = policy(a)
    raw = p.model_dump(mode="json")
    raw["taxonomy"]["nodes"].reverse()
    raw["global_facets"].reverse()
    raw["scopes"][0]["facets"].reverse()
    assert digest(compile_policy(p, a)) == digest(
        compile_policy(ContextualFacetPolicy.model_validate(raw), a)
    )
    raw = p.model_dump(mode="json")
    raw["scopes"][0]["facets"][1]["domain"]["values"].reverse()
    assert digest(compile_policy(p, a)) != digest(
        compile_policy(ContextualFacetPolicy.model_validate(raw), a)
    )


@pytest.mark.parametrize(
    "kind",
    [
        "cycle",
        "missing_parent",
        "duplicate",
        "priority",
        "finite_limit",
        "finite_type",
        "numeric",
        "curated",
        "unknown_field",
        "unavailable_profile",
        "domain_bytes",
        "missing_direct",
        "deep_tree",
    ],
)
def test_invalid_policy_cannot_compile(kind):
    a = compiled()
    raw = policy(a).model_dump(mode="json")
    if kind == "cycle":
        raw["taxonomy"]["nodes"][0]["parent"] = "phones"
    if kind == "missing_parent":
        raw["taxonomy"]["nodes"][1]["parent"] = "missing"
    if kind == "duplicate":
        raw["taxonomy"]["nodes"].append(deepcopy(raw["taxonomy"]["nodes"][0]))
    if kind == "priority":
        raw["scopes"][0]["facets"][0]["priority"] = 1
    if kind == "finite_limit":
        raw["scopes"][0]["facets"][1]["initial_limit"] = 1
    if kind == "finite_type":
        raw["scopes"][0]["facets"][1]["domain"]["values"] = ["true", "false"]
    if kind == "numeric":
        raw["global_facets"][0]["field"] = "title"
    if kind == "curated":
        raw["global_facets"][1]["domain"] = {"kind": "curated", "values": ["a"]}
    if kind == "unknown_field":
        raw["tenant_id"] = "forged"
    if kind == "unavailable_profile":
        raw["scopes"][0]["profile_id"] = None
    if kind == "domain_bytes":
        raw["scopes"][0]["facets"][0]["domain"] = {"kind": "fixed", "values": ["😀" * 129]}
    if kind == "missing_direct":
        raw["category_field"] = "brand"
    if kind == "deep_tree":
        raw["taxonomy"]["nodes"] = [
            {"id": str(i), "parent": str(i - 1) if i else None, "priority": i} for i in range(33)
        ]
    with pytest.raises((AcceptanceError, ValidationError)):
        compile_policy(ContextualFacetPolicy.model_validate(raw), a)


@pytest.mark.skipif(
    "TEST_ADMIN_URL" not in __import__("os").environ, reason="real dependencies required"
)
def test_real_publication_cas_integrity_and_tenant_isolation(contextual_fixture):
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import text
    from test_contextual_facet_journeys import call

    f = contextual_fixture
    publication = {
        "publication_id": "first",
        "expected_head_revision": None,
        "candidate": f["contextual_candidate"],
    }
    assert call(f, "/v1/contextual-facet-policies/revisions", publication).status_code == 200
    changed = deepcopy(publication)
    changed["candidate"]["global_facets"][0]["browse_size"] = 2
    assert call(f, "/v1/contextual-facet-policies/revisions", changed).status_code == 409
    changed["candidate"]["revision"] = 2
    changed["expected_head_revision"] = 1

    def publish(i):
        return call(
            f, "/v1/contextual-facet-policies/revisions", {**changed, "publication_id": str(i)}
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, range(2)))
    assert sorted(r.status_code for r in results) == [201, 409]
    c = changed["candidate"]["compilation_id"]
    headers = {"Authorization": "Bearer " + f["tokens"][0]}
    head = f["client"].get(
        "/v1/contextual-facet-policies/head", params={"compilation_id": c}, headers=headers
    )
    assert head.status_code == 200 and head.json()["revision"] == 2
    old = f["client"].get(
        f"/v1/contextual-facet-policies/compilations/{c}/revisions/1", headers=headers
    )
    assert old.json()["policy_digest"] == f["contextual_policy"]["policy_digest"]
    foreign = f["client"].get(
        "/v1/contextual-facet-policies/head",
        params={"compilation_id": c},
        headers={"Authorization": "Bearer " + f["tokens"][1]},
    )
    assert foreign.status_code == 404
    with f["admin"].connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
