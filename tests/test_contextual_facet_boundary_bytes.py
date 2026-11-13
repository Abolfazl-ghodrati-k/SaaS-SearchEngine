"""Actual JSONB logical-budget edges, replay and different-facet races."""

import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_contextual_facet_completion import evidence
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_indexing import indexing as indexing
from test_projection import projection as projection

from search_platform.indexing.document import canonical_json, identity
from search_platform.search import indexed
from search_platform.search.contextual import decode
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


@pytest.mark.parametrize("race", [False, True])
def test_real_session_boundary_budget_exact_and_adjacent_bytes(contextual_fixture, race):
    f = contextual_fixture
    candidate = {
        **f["contextual_candidate"],
        "revision": 2,
        "global_facets": [
            f["contextual_candidate"]["global_facets"][0],
            {**f["contextual_candidate"]["global_facets"][0], "id": "brand_browse", "priority": 2},
        ],
        "default_global_facets": ["brand", "brand_browse"],
    }
    assert (
        call(
            f,
            "/v1/contextual-facet-policies/revisions",
            {"candidate": candidate, "publication_id": "byte-budget", "expected_head_revision": 1},
        ).status_code
        == 201
    )
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    settings = f["client"].app.state.settings
    token_hash = decode(first.json()["context"]["token"], "context", settings)[0]
    claims = verify_bearer("Bearer " + f["tokens"][0], settings)
    insert = text(
        "INSERT INTO platform.indexed_facet_boundary VALUES(:t,:s,:token,:facet,:page,CAST(:p AS jsonb))"
    )

    def value_bytes(n, first):
        n -= 4
        return first + "😀" * (n // 4) + ("", "x", "é", "€")[n % 4]

    def payload(extra):
        left = min(508, extra)
        return {
            "input": {"value": value_bytes(4 + left, "😀")},
            "output": {"value": value_bytes(4 + extra - left, "😁")},
            "metadata": {"complete": False, "completion_reason": "window", "next": True},
            "digest": "0" * 64,
            "content_digest": "0" * 64,
        }

    with f["admin"].connect() as c:
        minimum = c.execute(
            text("SELECT octet_length(CAST(:p AS jsonb)::text)"), {"p": canonical_json(payload(0))}
        ).scalar_one()
        used = c.execute(
            text(
                "SELECT sum(octet_length(payload::text)+octet_length(facet_id)+32) FROM platform.indexed_facet_boundary WHERE token_hash=:token"
            ),
            {"token": token_hash},
        ).scalar_one()

    def params(facet, page, logical_size):
        extra = logical_size - minimum - len(facet.encode()) - 32
        assert 0 <= extra <= 1016
        p = payload(extra)
        assert all(
            len(p[k]["value"]) <= 128 and len(p[k]["value"].encode()) <= 512
            for k in ("input", "output")
        )
        return {
            "t": claims.tenant_id,
            "s": claims.source_id,
            "token": token_hash,
            "facet": facet,
            "page": page,
            "p": canonical_json(p),
        }

    keys = [(facet, page) for facet in ("brand", "brand_browse") for page in range(1, 39)]
    position = 0
    # Leave two rows to distribute the remaining bytes exactly. All synthetic
    # boundaries obey native type/length/order bounds and carry no bucket pages.
    while True:
        facet, page = keys[position]
        maximum = minimum + len(facet.encode()) + 32 + 1016
        if 65536 - used <= 2 * maximum:
            break
        with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
            c.execute(insert, params(facet, page, maximum))
        used += maximum
        position += 1
    facet, page = keys[position]
    half = (65536 - used) // 2
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        c.execute(insert, params(facet, page, half))
    used += half
    facet, page = keys[position + 1]
    remaining = 65536 - used
    measurements = []
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        for delta in (-1, 0, 1):
            sp = c.begin_nested()
            try:
                if delta == 1:
                    with pytest.raises(DBAPIError, match="facet_state_limit"):
                        c.execute(insert, params(facet, page, remaining + delta))
                else:
                    c.execute(insert, params(facet, page, remaining + delta))
                    actual = c.execute(
                        text(
                            "SELECT sum(octet_length(payload::text)+octet_length(facet_id)+32) FROM platform.indexed_facet_boundary WHERE token_hash=:token"
                        ),
                        {"token": token_hash},
                    ).scalar_one()
                    assert actual == 65536 + delta
                measurements.append({"logical_bytes": 65536 + delta, "accepted": delta <= 0})
            finally:
                sp.rollback()
    winning = params(facet, page, remaining)
    if race:

        def append(p):
            try:
                with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
                    c.execute(insert, p)
                return "ok", p
            except DBAPIError as exc:
                assert "facet_state_limit" in str(exc.orig)
                return "facet_state_limit", p

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(append, [winning, params("brand", 39, remaining)]))
        assert sorted(r[0] for r in results) == ["facet_state_limit", "ok"]
        winning = next(p for status, p in results if status == "ok")
    else:
        with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
            c.execute(insert, winning)
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        before = c.execute(
            text(
                "SELECT count(*),sum(octet_length(payload::text)+octet_length(facet_id)+32),max(octet_length(payload::text)) FROM platform.indexed_facet_boundary WHERE token_hash=:token"
            ),
            {"token": token_hash},
        ).one()
        assert before[1] == 65536 and before[2] < 2048
        assert c.execute(insert, winning).rowcount == 0  # immutable match precedes cap
        assert (
            c.execute(
                text(
                    "SELECT count(*) FROM platform.indexed_facet_boundary WHERE token_hash=:token"
                ),
                {"token": token_hash},
            ).scalar_one()
            == before[0]
        )
    evidence(
        "boundary-budget-" + str(race).lower(),
        {
            "edges": measurements,
            "different_facet_race": race,
            "rows": before[0],
            "actual_logical_bytes": before[1],
            "largest_payload_jsonb": before[2],
            "per_row_limit": 2048,
        },
    )


def test_sibling_consumes_reservation_during_engine_io_without_partial_publication(
    contextual_fixture, monkeypatch
):
    f = contextual_fixture
    candidate = {
        **f["contextual_candidate"],
        "revision": 2,
        "global_facets": [
            f["contextual_candidate"]["global_facets"][0],
            {**f["contextual_candidate"]["global_facets"][0], "id": "brand_browse", "priority": 2},
        ],
        "default_global_facets": ["brand", "brand_browse"],
    }
    assert (
        call(
            f,
            "/v1/contextual-facet-policies/revisions",
            {
                "candidate": candidate,
                "publication_id": "reservation-race",
                "expected_head_revision": 1,
            },
        ).status_code
        == 201
    )
    app = f["client"].app.state
    claims = verify_bearer("Bearer " + f["tokens"][0], app.settings)
    with f["admin"].connect() as c:
        name = c.execute(
            text(
                "SELECT physical_index FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
            ),
            {"t": f["tenants"][0]},
        ).scalar_one()
    app.search_engine.request(
        "POST", f"/{name}/_update/{identity(f['tenants'][0], 'b')}", json={"doc": {"brand_id": "z"}}
    ).raise_for_status()
    app.search_engine.request("POST", f"/{name}/_refresh").raise_for_status()
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    r = first.json()
    token_hash = decode(r["context"]["token"], "context", app.settings)[0]
    original = indexed._finalize
    before = None

    def finalize(engine, budget, result):
        nonlocal before
        assert result["boundaries"][0]["payload"]["metadata"]["next"]
        payload = {
            "input": {"value": "😀" * 128},
            "output": {"value": "😁" * 128},
            "metadata": {"complete": False, "completion_reason": "window", "next": True},
            "digest": "0" * 64,
            "content_digest": "0" * 64,
        }
        with authenticated_transaction(engine, claims, compact=True) as (c, _):
            used = c.execute(
                text(
                    "SELECT sum(octet_length(payload::text)+octet_length(facet_id)+32) FROM platform.indexed_facet_boundary WHERE token_hash=:token"
                ),
                {"token": token_hash},
            ).scalar_one()
            for facet, page in [(g, p) for g in ("brand", "brand_browse") for p in range(2, 39)]:
                if used > 63500:
                    break
                c.execute(
                    text(
                        "INSERT INTO platform.indexed_facet_boundary VALUES(:t,:s,:token,:facet,:page,CAST(:p AS jsonb))"
                    ),
                    {
                        "t": claims.tenant_id,
                        "s": claims.source_id,
                        "token": token_hash,
                        "facet": facet,
                        "page": page,
                        "p": canonical_json(payload),
                    },
                )
                used = c.execute(
                    text(
                        "SELECT sum(octet_length(payload::text)+octet_length(facet_id)+32) FROM platform.indexed_facet_boundary WHERE token_hash=:token"
                    ),
                    {"token": token_hash},
                ).scalar_one()
            row_bytes = c.execute(
                text("SELECT octet_length(CAST(:p AS jsonb)::text)+octet_length('brand')+32"),
                {"p": canonical_json(result["boundaries"][0]["payload"])},
            ).scalar_one()
            assert used + row_bytes <= 65536 < used + row_bytes + 2144
            before = c.execute(
                text(
                    "SELECT count(*),sum(octet_length(payload::text)+octet_length(facet_id)+32) FROM platform.indexed_facet_boundary WHERE token_hash=:token"
                ),
                {"token": token_hash},
            ).one()
        # Commit a non-ok SQL result deliberately: persistence must still roll back.
        with indexed._completion(engine) as c:
            status = c.execute(
                text("SELECT platform.finalize_indexed_request(:lease,:binding,CAST(:r AS jsonb))"),
                {
                    "lease": budget["lease"],
                    "binding": budget["binding"],
                    "r": canonical_json(result),
                },
            ).scalar_one()
            assert status == "facet_state_limit"
        return original(engine, budget, result)

    monkeypatch.setattr(indexed, "_finalize", finalize)
    response = call(f, "/v2/search/facets/more", {"cursor": r["facets"][0]["more_cursor"]})
    assert (
        response.status_code == 422
        and response.json()["error"]["code"] == "SEARCH_FACET_STATE_LIMIT"
    ), response.text
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT count(*),sum(octet_length(payload::text)+octet_length(facet_id)+32) FROM platform.indexed_facet_boundary WHERE token_hash=:token"
                ),
                {"token": token_hash},
            ).one()
            == before
        )
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
        assert (
            c.execute(
                text(
                    "SELECT facet_snapshot FROM platform.indexed_search_session WHERE token_hash=:token"
                ),
                {"token": token_hash},
            ).scalar_one()["facets"]
            == r["facets"]
        )
