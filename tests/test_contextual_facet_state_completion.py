"""Live v2 pin, page-zero replay, migration-history and bounded-array gates."""

import asyncio
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_contextual_facet_completion import evidence, observed
from test_contextual_facet_journeys import call
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_generation_retirement import request_retirement
from test_indexing import indexing as indexing
from test_plan_generation_activation import take_activation
from test_profile_search import replacement_profile
from test_profile_search import transitioning_profile as transitioning_profile
from test_projection import projection as projection

from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.indexing import plan_activation
from search_platform.indexing.document import canonical_json, identity
from search_platform.search import contextual, indexed
from search_platform.search.expiry import expire_sessions
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def test_terminal_v2_pin_survives_real_activation_until_release_and_expiry(
    contextual_fixture, transitioning_profile
):
    f = contextual_fixture
    with f["admin"].connect() as c:
        old = dict(
            c.execute(
                text(
                    "SELECT * FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                ),
                {"t": f["tenants"][0]},
            )
            .mappings()
            .one()
        )
    first = call(f, "/v2/search", {"q": "shared", "size": 4, "explore_facets": True})
    empty = call(f, "/v2/search", {"q": "no-match", "size": 4, "explore_facets": True})
    assert first.status_code == empty.status_code == 200
    new, activate = replacement_profile(f, {**old, "generation_id": str(old["generation_id"])}, 0.1)
    activate()
    assert plan_activation.process(f["worker"], f["adapter"], take_activation(f)) == "active"
    assert new["generation_id"] != str(old["generation_id"])
    blocked = request_retirement(f, old["generation_id"])[0]
    assert (
        blocked.status_code == 409 and blocked.json()["error"]["code"] == "GENERATION_SEARCH_PINNED"
    )
    # The new compilation has no policy; the accepted old context is independent.
    assert call(f, "/v2/search", {"q": "shared"}).status_code == 409
    assert (
        call(
            f, "/v2/search/facets/more", {"cursor": first.json()["facets"][0]["more_cursor"]}
        ).status_code
        == 200
    )
    assert (
        call(
            f, "/v2/search/contexts/release", {"context": first.json()["context"]["token"]}
        ).status_code
        == 204
    )
    assert request_retirement(f, old["generation_id"])[0].status_code == 409
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.indexed_search_session SET created_at=clock_timestamp()-interval '100 seconds',expires_at=clock_timestamp()-interval '1 second' WHERE tenant_id=:t"
            ),
            {"t": f["tenants"][0]},
        )
    assert expire_sessions(f["worker"], f["client"].app.state.search_engine, f["tenants"][0]) == 1
    assert request_retirement(f, old["generation_id"])[0].status_code == 201


def test_initial_page_zero_concurrent_duplicate_uses_committed_completion(
    contextual_fixture, monkeypatch
):
    f = contextual_fixture
    app = f["client"].app.state
    claims = verify_bearer("Bearer " + f["tokens"][0], app.settings)
    original = indexed._finalize
    attempted = False

    def finalize(engine, budget, result):
        nonlocal attempted
        if attempted:
            return original(engine, budget, result)
        attempted = True
        with f["admin"].connect() as c:
            saved = c.execute(
                text(
                    "SELECT generation_id,indexed_operation FROM platform.search_request_lease WHERE token=:lease"
                ),
                {"lease": budget["lease"]},
            ).one()
        duplicates = []
        for _ in range(2):
            operation = {**saved.indexed_operation, "binding": secrets.token_urlsafe(32)}
            with authenticated_transaction(engine, claims, compact=True) as (c, _):
                lease = c.execute(
                    text("SELECT platform.acquire_indexed_budget(:g,CAST(:o AS jsonb))"),
                    {"g": saved.generation_id, "o": canonical_json(operation)},
                ).scalar_one()
            duplicates.append({"lease": lease, "binding": operation["binding"]})
        committed = original(engine, budget, result)
        proposed = deepcopy(result)
        proposed["facets"]["facets"][0].update(completion_reason="state_limit", more_cursor=None)
        proposed["boundaries"][0]["payload"]["metadata"] = {
            "complete": False,
            "completion_reason": "state_limit",
            "next": False,
        }
        proposed["boundaries"][0]["payload"]["digest"] = "0" * 64
        with ThreadPoolExecutor(max_workers=2) as pool:
            copies = list(
                pool.map(lambda duplicate: original(engine, duplicate, proposed), duplicates)
            )
        assert all(
            copy["snapshot"] == committed["snapshot"]
            and copy["boundaries"] == committed["boundaries"]
            for copy in copies
        )
        with f["admin"].connect() as c:
            assert (
                c.execute(
                    text("SELECT count(*) FROM platform.indexed_facet_boundary WHERE tenant_id=:t"),
                    {"t": f["tenants"][0]},
                ).scalar_one()
                == 1
            )
            assert (
                c.execute(
                    text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                    {"t": f["tenants"][0]},
                ).scalar_one()
                == 0
            )
        return committed

    monkeypatch.setattr(indexed, "_finalize", finalize)
    response = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert response.status_code == 200, response.text
    assert response.json()["facets"][0]["more_cursor"]


def test_page_40_and_forced_boundary_owner_isolation(contextual_fixture):
    f = contextual_fixture
    settings = f["client"].app.state.settings
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    token_hash, nonce, _, _ = contextual.decode(
        first.json()["context"]["token"], "context", settings
    )
    claims = verify_bearer("Bearer " + f["tokens"][0], settings)
    foreign = verify_bearer("Bearer " + f["other"], settings)
    payload = {
        "input": {"value": "0"},
        "output": {"value": "a"},
        "metadata": {"complete": False, "completion_reason": "window", "next": True},
        "digest": "0" * 64,
        "content_digest": "0" * 64,
    }
    sql = text(
        "INSERT INTO platform.indexed_facet_boundary VALUES(:t,:s,:token,'brand',39,CAST(:p AS jsonb))"
    )
    params = {
        "t": claims.tenant_id,
        "s": claims.source_id,
        "token": token_hash,
        "p": canonical_json(payload),
    }
    with authenticated_transaction(f["runtime"], foreign, compact=True) as (c, _):
        assert (
            c.execute(text("SELECT count(*) FROM platform.indexed_facet_boundary")).scalar_one()
            == 0
        )
        with pytest.raises(DBAPIError), c.begin_nested():
            c.execute(sql, params)
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        c.execute(sql, params)
        with pytest.raises(DBAPIError), c.begin_nested():
            c.execute(text("UPDATE platform.indexed_facet_boundary SET payload=payload"))
    response = call(
        f, "/v2/search/facets/more", {"cursor": contextual.token(nonce, "facet", 40, 0, settings)}
    )
    assert response.status_code == 200, response.text
    g = response.json()["facet"]
    assert not g["complete"] and g["completion_reason"] == "page_limit" and g["more_cursor"] is None
    assert (
        call(
            f,
            "/v2/search/facets/more",
            {"cursor": contextual.token(nonce, "facet", 41, 0, settings)},
        ).status_code
        == 400
    )


def test_cancellation_releases_only_newly_owned_resources(contextual_fixture, monkeypatch):
    f = contextual_fixture
    app = f["client"].app.state
    claims = verify_bearer("Bearer " + f["tokens"][0], app.settings)
    original = app.search_engine.request
    calls = []

    def cancelled(method, path, **kwargs):
        calls.append((method, "search" if path == "/_search" else "pit"))
        if path == "/_search":
            raise asyncio.CancelledError()
        return original(method, path, **kwargs)

    monkeypatch.setattr(app.search_engine, "request", cancelled)
    with pytest.raises(asyncio.CancelledError):
        contextual.run(
            app.engine, app.search_engine, app.settings, claims, ContextualFirst(q="shared", size=1)
        )
    assert calls == [("POST", "pit"), ("POST", "search"), ("DELETE", "pit")]
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 0
        )


def test_history_safe_downgrade_with_real_nullable_v2_session(contextual_fixture, monkeypatch):
    f = contextual_fixture
    first = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert first.status_code == 200, first.text
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "impl02b_history_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    tables = (
        "tenant",
        "source_registration",
        "lexical_registry_revision",
        "lexical_registry_compilation",
        "contextual_facet_policy_revision",
        "contextual_facet_policy_head",
        "indexed_search_session",
    )
    with f["admin"].connect() as c:
        rows = {
            table: list(
                c.execute(
                    text(f"SELECT to_jsonb(r) FROM platform.{table} r WHERE tenant_id=:t"),
                    {"t": f["tenants"][0]},
                ).scalars()
            )
            for table in tables
        }
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0085")
        with isolated.begin() as c:
            for table in tables:
                for value in rows[table]:
                    c.execute(
                        text(
                            f"INSERT INTO platform.{table} SELECT * FROM jsonb_populate_record(NULL::platform.{table},CAST(:v AS jsonb))"
                        ),
                        {"v": canonical_json(value)},
                    )
            assert (
                c.execute(
                    text("SELECT indexed_group_total FROM platform.indexed_search_session")
                ).scalar_one()
                is None
            )
        for expired in (False, True):
            if expired:
                with isolated.begin() as c:
                    c.execute(
                        text(
                            "UPDATE platform.indexed_search_session SET created_at=clock_timestamp()-interval '100 seconds',expires_at=clock_timestamp()-interval '1 second'"
                        )
                    )
            with pytest.raises(
                DBAPIError, match="Drain v2 sessions/leases and archive policy history"
            ):
                command.downgrade(config, "0084")
        with isolated.begin() as c:
            c.execute(text("DELETE FROM platform.indexed_search_session"))
        with pytest.raises(DBAPIError, match="archive policy history"):
            command.downgrade(config, "0084")
        with isolated.begin() as c:
            c.execute(text("DELETE FROM platform.contextual_facet_policy_head"))
            c.execute(text("DELETE FROM platform.contextual_facet_policy_revision"))
            source = rows["source_registration"][0]
            c.execute(
                text(
                    "INSERT INTO platform.search_request_lease(token,tenant_id,source_id,principal_id,credential_version,expires_at,indexed_request,indexed_operation) VALUES(:l,:t,:s,:p,:v,clock_timestamp()-interval '1 second',true,'{\"kind\":\"contextual_first\"}'::jsonb)"
                ),
                {
                    "l": uuid4(),
                    "t": source["tenant_id"],
                    "s": source["source_id"],
                    "p": source["principal_id"],
                    "v": source["credential_version"],
                },
            )
        with pytest.raises(DBAPIError, match="Drain v2 sessions/leases"):
            command.downgrade(config, "0084")
        with isolated.begin() as c:
            c.execute(text("DELETE FROM platform.search_request_lease"))
        command.downgrade(config, "0084")
        with isolated.connect() as c:
            assert c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0084"
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()


def test_managed_maximum_page_and_retained_arrays_use_real_route(indexing, monkeypatch):
    import test_profile_search as profiles
    from test_extended_rich_profile import extended
    from test_indexed_compact_hits import document

    f = indexing
    publication = profiles.registry_publication

    def max_page(*args, **kwargs):
        from test_lexical_registry import field

        kwargs["pagination"] = {"default_size": 20, "maximum_size": 100}
        kwargs["fields"] = kwargs["fields"] + [
            field(
                name="category",
                path="category_direct_ids",
                type="keyword",
                filterable=True,
                facetable=True,
            )
        ]
        return publication(*args, **kwargs)

    monkeypatch.setattr(profiles, "registry_publication", max_page)
    extended(f, monkeypatch)
    with f["admin"].connect() as c:
        generation = (
            c.execute(
                text(
                    "SELECT * FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                ),
                {"t": f["tenants"][0]},
            )
            .mappings()
            .one()
        )
    values = ["v" + str(i).zfill(2) for i in range(20)]
    candidate = {
        "schema_version": "1.0",
        "compilation_id": generation["compilation_id"],
        "compiled_semantic_digest": generation["compiled_semantic_digest"],
        "revision": 1,
        "global_facets": [
            {
                "id": "brand" + str(i),
                "field": "brand",
                "priority": i,
                "domain": {"kind": "fixed", "values": values},
                "initial_limit": 20,
            }
            for i in range(2)
        ],
        "default_global_facets": ["brand0", "brand1"],
        "taxonomy": {
            "id": "max-taxonomy",
            "revision": "one",
            "nodes": [{"id": "devices", "parent": None, "priority": 0}],
        },
        "category_field": "category",
        "scopes": [
            {
                "id": "devices",
                "root_category_id": "devices",
                "include_descendants": False,
                "profile_id": "max-profile",
                "attribute_filter_fields": ["color"],
                "facets": [
                    {
                        "id": "color" + str(i),
                        "field": "color",
                        "priority": i,
                        "domain": {"kind": "fixed", "values": values},
                        "initial_limit": 20,
                    }
                    for i in range(2, 4)
                ],
                "default_facets": ["color2", "color3"],
            }
        ],
    }
    assert (
        call(
            f,
            "/v1/contextual-facet-policies/revisions",
            {"candidate": candidate, "publication_id": "arrays", "expected_head_revision": None},
        ).status_code
        == 201
    )
    app = f["client"].app.state
    monkeypatch.setattr(app.settings, "search_indexed_enabled", True)
    observations = []
    try:
        for shape in ("short", "retained_long_arrays", "escaped_ids_title", "combined"):
            app.search_engine.request(
                "POST",
                f"/{generation['physical_index']}/_delete_by_query",
                params={"refresh": "true"},
                json={"query": {"match": {"title": "byteshape"}}},
            ).raise_for_status()
            lines = []
            for i in range(101):
                item_id = f"byte-{i:03}" + (
                    '\\"' * 60 if shape in ("escaped_ids_title", "combined") else ""
                )
                doc = document(item_id)
                doc.update(
                    tenant_id=f["tenants"][0],
                    title="byteshape "
                    + ('\\"' * 507 if shape in ("escaped_ids_title", "combined") else "synthetic"),
                    lifecycle="active",
                    searchable=True,
                    brand_id="v00",
                    category_direct_ids=["devices"],
                    attributes=[{"key": "color", "kind": "categorical", "value_ids": ["v00"]}],
                )
                for n, offer in enumerate(doc["offers"]):
                    offer["service_area_ids"] = (
                        ["a"]
                        if shape not in ("retained_long_arrays", "combined")
                        else [str(j).zfill(3) + "x" * 125 for j in range(32)]
                    )
                    if shape in ("escaped_ids_title", "combined"):
                        offer["offer_id"] = str(n).zfill(4) + '\\"' * 62
                lines.extend(
                    [
                        canonical_json(
                            {
                                "index": {
                                    "_index": generation["physical_index"],
                                    "_id": identity(f["tenants"][0], item_id),
                                }
                            }
                        ),
                        canonical_json(doc),
                    ]
                )
            response = app.search_engine.request(
                "POST",
                "/_bulk",
                content=("\n".join(lines) + "\n").encode(),
                headers={"Content-Type": "application/x-ndjson"},
            )
            assert response.status_code == 200 and not response.json()["errors"]
            app.search_engine.request(
                "POST", f"/{generation['physical_index']}/_refresh"
            ).raise_for_status()
            with observed(f, monkeypatch) as counts:
                response = call(
                    f,
                    "/v2/search",
                    {
                        "q": "byteshape",
                        "category_scopes": ["devices"],
                        "size": 100,
                        "sort": {"field": "area", "direction": "asc"},
                        "filters": [
                            {"field": "brand", "operator": "in", "value": values[:8]},
                            {"field": "color", "operator": "in", "value": values[:8]},
                        ],
                    },
                )
            assert response.status_code == 200, response.text
            assert len(response.json()["items"]) == 100 and response.json()["item_total"] == 101
            expected = (
                "0000" + '\\"' * 62 if shape in ("escaped_ids_title", "combined") else "offer-001"
            )
            assert set(response.json()["selected_offers"].values()) == {expected}
            assert sum(len(g["buckets"]) for g in response.json()["facets"]) == 80
            assert sum(len(g["selected"]) for g in response.json()["facets"]) == 32
            assert (
                call(
                    f,
                    "/v2/search/contexts/release",
                    {"context": response.json()["context"]["token"]},
                ).status_code
                == 204
            )
            assert sum(e["operation"] == "search" for e in counts["engine"]) == 1
            with f["admin"].connect() as c:
                assert (
                    c.execute(
                        text(
                            "SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:t"
                        ),
                        {"t": f["tenants"][0]},
                    ).scalar_one()
                    == 0
                )
                assert (
                    c.execute(
                        text(
                            "SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"
                        ),
                        {"t": f["tenants"][0]},
                    ).scalar_one()
                    == 0
                )
            observations.append(
                {
                    "shape": shape,
                    "status": response.status_code,
                    "public_bytes": len(response.content),
                    **counts,
                }
            )
            app.search_engine.request(
                "POST",
                f"/{generation['physical_index']}/_delete_by_query",
                json={"query": {"match": {"title": "byteshape"}}},
                params={"refresh": "true"},
            ).raise_for_status()
        evidence("managed-array-route", observations)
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
