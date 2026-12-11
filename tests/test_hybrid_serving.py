"""Public hybrid routing and application-role canonical proofs."""

from contextlib import contextmanager
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError
from test_hybrid_jobs import materialize
from test_hybrid_query import actual_candidate, seed_visibility
from test_hybrid_query import pg as pg
from test_hybrid_query import query_env as query_env
from test_hybrid_query import vector_env as vector_env

from search_platform.configuration.settings import Settings
from search_platform.contracts.hybrid_search import HYBRID_SEARCH_PATH
from search_platform.hybrid import store
from search_platform.infrastructure.local_provision import issue_token
from search_platform.main import app
from search_platform.search.admission import detached_budget
from search_platform.search.profile import compile_query
from search_platform.tenancy.authentication import authenticated_transaction


@contextmanager
def client_for(env, monkeypatch):
    with monkeypatch.context() as patch:
        for key, value in {
            "API_ROLE": "search",
            "SEARCH_HYBRID_ENABLED": "true",
            "SEARCH_HYBRID_VECTOR_ENABLED": "true",
            "SEARCH_HYBRID_QUERY_ENABLED": "true",
            "SEARCH_HYBRID_PUBLIC_ENABLED": "true",
            "SEARCH_HYBRID_EMBEDDING_URL": "http://encoder/v1/embeddings",
            "SEARCH_HYBRID_QUERY_TIMEOUT_MS": "3000",
            "SEARCH_HYBRID_METADATA_TIMEOUT_MS": "500",
            "SEARCH_HYBRID_VERIFICATION_RESERVE_MS": "500",
        }.items():
            patch.setenv(key, value)
        patch.setattr("search_platform.main.build_engine", lambda _: env["app"])
        with TestClient(app) as client:
            claims = env["claims"]
            token = issue_token(
                app.state.settings,
                claims.tenant_id,
                claims.source_id,
                claims.sub,
                claims.credential_version,
            )
            yield client, {"Authorization": f"Bearer {token}"}


def test_public_switch_defaults_off_and_hides_unavailable_route(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused@localhost/unused")
    monkeypatch.setenv("AUTH_SIGNING_KEY", "synthetic-hybrid-http-signing-key")
    monkeypatch.delenv("SEARCH_HYBRID_PUBLIC_ENABLED", raising=False)
    assert not Settings().search_hybrid_public_enabled
    with TestClient(app) as client:
        assert app.state.hybrid_search is None
        response = client.post(HYBRID_SEARCH_PATH, json={"q": "کفش"})
        assert response.status_code == 404


def test_public_query_uses_application_proofs_and_shared_cross_replica_admission(
    query_env, monkeypatch
):
    env = query_env
    seed_visibility(env)
    value = actual_candidate(env)

    async def lexical(context, request):
        assert request.filters == []
        return (value,)

    async def semantic(context, request):
        assert context.target.name == env["target"].name
        assert context.physical_uuid == "query-test-uuid"
        with env["admin"].connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:tenant"
                    ),
                    {"tenant": env["tenant"]},
                ).scalar_one()
                == 1
            )
        return (value,)

    with client_for(env, monkeypatch) as (client, headers):
        backend = app.state.hybrid_search.backend
        backend.lexical = AsyncMock(side_effect=lexical)
        backend.semantic = AsyncMock(side_effect=semantic)
        response = client.post(HYBRID_SEARCH_PATH, json={"q": "test", "size": 1}, headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "generation_id": str(env["generation"]),
            "result_scope": "bounded_candidates",
            "ranking": "hybrid",
            "items": [{"item_id": value.item_id, "title": "خودکار قرمز"}],
        }
        backend.semantic.assert_awaited_once()

        # A separate pool holds the last allowed lease, as an independent API
        # replica would, while the HTTP request uses the application's own pool.
        with env["admin"].begin() as connection:
            connection.execute(text("UPDATE platform.search_budget_policy SET tenant_capacity=1"))
        other = create_engine(env["app"].url)

        @event.listens_for(other, "begin")
        def role(connection):
            connection.exec_driver_sql("SET LOCAL ROLE search_app")

        try:
            with detached_budget(other, env["claims"]):
                rejected = client.post(HYBRID_SEARCH_PATH, json={"q": "test"}, headers=headers)
                assert rejected.status_code == 429
                assert rejected.json()["error"]["code"] == "SEARCH_RATE_OR_CONCURRENCY_LIMIT"
                backend.lexical.assert_awaited_once()
        finally:
            other.dispose()

        async def pause_before_proof(context, request):
            store.set_enabled(env["worker"], env["tenant"], env["generation"], False)
            return (value,)

        backend.semantic.side_effect = pause_before_proof
        fallback = client.post(HYBRID_SEARCH_PATH, json={"q": "test"}, headers=headers)
        assert fallback.status_code == 200, fallback.text
        assert fallback.json()["ranking"] == "lexical"
        assert fallback.json()["items"] == response.json()["items"]

        rejected = client.post(
            HYBRID_SEARCH_PATH, json={"q": "test", "cursor": "v3.invalid"}, headers=headers
        )
        assert rejected.status_code == 400
        assert backend.lexical.await_count == 2
        with env["admin"].connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:tenant"
                    ),
                    {"tenant": env["tenant"]},
                ).scalar_one()
                == 0
            )


def test_serving_metadata_requires_source_context_and_keeps_private_columns(query_env):
    env = query_env
    query = text("SELECT physical_uuid FROM platform.hybrid_vector_index")
    with env["app"].begin() as connection:
        assert connection.execute(query).all() == []
    with authenticated_transaction(env["app"], env["claims"], compact=True) as (connection, _):
        assert connection.execute(query).scalars().all() == ["query-test-uuid"]
        connection.execute(text("SELECT set_config('app.credential_version','0',true)"))
        assert connection.execute(query).all() == []
    for sql in (
        "SELECT input_text FROM platform.hybrid_embedding_work",
        "SELECT vector FROM platform.hybrid_embedding_cache",
        "UPDATE platform.hybrid_generation SET enabled=false",
    ):
        with (
            pytest.raises(DBAPIError),
            authenticated_transaction(env["app"], env["claims"], compact=True) as (connection, _),
        ):
            connection.execute(text(sql))


def test_configured_whole_sku_uses_exact_terms_and_canonical_proof(query_env, monkeypatch):
    env = query_env
    monkeypatch.setenv("SEARCH_HYBRID_EXACT_SKU_PREFIXES", '["PEN-R-"]')
    materialize(env, catalog={"identifiers": ["PEN-R-101"]})
    seed_visibility(env)
    value = actual_candidate(env)

    async def lexical(context, request):
        body, _, _ = compile_query(context.artifact, request, context.tenant_id)
        assert context.target is None
        assert {"term": {"identifiers": request.q.strip()}} in body["query"]["bool"]["filter"]
        # A stale or overbroad hit still needs to match the canonical SKU.
        return (value,)

    with client_for(env, monkeypatch) as (client, headers):
        backend = app.state.hybrid_search.backend
        backend.lexical = AsyncMock(side_effect=lexical)
        backend.semantic = AsyncMock()
        for q, expected in (("  PEN-R-101  ", 1), ("PEN-R-999", 0)):
            result = client.post(HYBRID_SEARCH_PATH, json={"q": q}, headers=headers)
            assert result.status_code == 200, result.text
            assert result.json()["ranking"] == "lexical"
            assert len(result.json()["items"]) == expected
            assert "diagnostics" not in result.json()
        backend.semantic.assert_not_awaited()

        # A multiword Persian request with a model code keeps ordinary retrieval.
        backend.lexical = AsyncMock(return_value=())
        backend.semantic = AsyncMock(return_value=())
        mixed = client.post(HYBRID_SEARCH_PATH, json={"q": "خودکار PEN-R-101"}, headers=headers)
        assert mixed.status_code == 200, mixed.text
        assert not backend.lexical.call_args.args[1].protected_identifiers
        backend.semantic.assert_awaited_once()
