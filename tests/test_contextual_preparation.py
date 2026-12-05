"""Real sequential RLS preparation and exact reversible installed function upgrade."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_contextual_facet_journeys import contextual_fixture as contextual_fixture
from test_indexing import indexing as indexing
from test_projection import projection as projection

from search_platform.infrastructure.local_provision import provision

pytestmark = pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")


def test_preparation_migration_owner_pool_and_restoration(monkeypatch):
    runtime_url = os.environ["DATABASE_URL"]
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "impl03_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    app = None
    config = Config("alembic.ini")
    signature = "platform.finalize_indexed_request(uuid,text,jsonb)"

    def definition(c):
        return c.execute(
            text("SELECT pg_get_functiondef(CAST(:s AS regprocedure))"), {"s": signature}
        ).scalar_one()

    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0085")
        principals = [provision(isolated, t, "source") for t in ("owner-a", "owner-b")]
        with isolated.begin() as c:
            original = definition(c)
            p, v = principals[0]
            c.execute(
                text("""INSERT INTO platform.indexed_search_session
                (tenant_id,source_id,token_hash,principal_id,credential_version,generation_id,generation_version,generation_epoch,
                compiled_semantic_digest,request_hash,security_hash,pit_id,frozen_at,expires_at)
                VALUES('owner-a','source',repeat('a',64),:p,:v,:g,1,1,'sha256:'||repeat('a',64),repeat('a',64),repeat('a',64),
                'synthetic-compatible-pit',clock_timestamp(),clock_timestamp()+interval '110 seconds')"""),
                {"p": p, "v": v, "g": uuid4()},
            )
            saved = c.execute(
                text("SELECT to_jsonb(s) FROM platform.indexed_search_session s")
            ).scalar_one()
            lease = uuid4()
            c.execute(
                text("""INSERT INTO platform.search_request_lease(token,tenant_id,source_id,principal_id,credential_version,expires_at,indexed_request)
                VALUES(:l,'owner-a','source',:p,:v,clock_timestamp()+interval '60 seconds',true)"""),
                {"l": lease, "p": p, "v": v},
            )
        with pytest.raises(DBAPIError, match="Drain indexed requests"):
            command.upgrade(config, "0086")
        with isolated.begin() as c:
            c.execute(text("DELETE FROM platform.search_request_lease"))
        command.upgrade(config, "0086")
        app_url = create_engine(runtime_url).url.set(database=database)
        app = create_engine(app_url, pool_size=1, max_overflow=0)
        stmt = text(
            "SELECT platform.prepare_contextual_request(:t,'source',:p,:v,:token,0,:cont,true,65536)"
        )
        for t, (p, v), valid in [
            ("owner-a", principals[0], True),
            ("owner-b", principals[1], True),
            ("owner-a", principals[0], False),
            ("owner-a", principals[0], True),
        ]:
            with app.begin() as c:
                result = c.execute(
                    stmt,
                    {"t": t, "p": p, "v": v if valid else v + 1, "token": "a" * 64, "cont": False},
                ).scalar_one()
                assert result["valid"] is valid
                rows = (
                    c.execute(text("SELECT token_hash FROM platform.indexed_search_session"))
                    .scalars()
                    .all()
                )
                assert rows == (["a" * 64] if t == "owner-a" and valid else [])
        with isolated.connect() as c:
            row = c.execute(
                text(
                    "SELECT prosecdef,proconfig,has_function_privilege('search_worker',oid,'EXECUTE') FROM pg_proc WHERE proname='prepare_contextual_request'"
                )
            ).one()
            assert row == (False, ["search_path=pg_catalog, pg_temp"], False)
            assert definition(c).count("platform.begin_indexed_finalization(") == 1
            assert (
                "ON CONFLICT DO NOTHING"
                not in definition(c)
                .split("IF operation->>'kind' LIKE 'contextual_%' THEN", 1)[1]
                .split("SELECT suppressed_items INTO actual FROM", 1)[0]
            )
        command.downgrade(config, "0085")
        with isolated.connect() as c:
            assert definition(c) == original
            assert (
                c.execute(
                    text("SELECT to_jsonb(s) FROM platform.indexed_search_session s")
                ).scalar_one()
                == saved
            )
        command.upgrade(config, "0086")
        with isolated.begin() as c:
            c.execute(
                text(
                    "INSERT INTO platform.search_request_lease(token,tenant_id,source_id,principal_id,credential_version,expires_at,indexed_request) VALUES(:l,'owner-a','source',:p,:v,clock_timestamp()+interval '60 seconds',true)"
                ),
                {"l": uuid4(), "p": principals[0][0], "v": principals[0][1]},
            )
        with pytest.raises(DBAPIError, match="Drain indexed requests"):
            command.downgrade(config, "0085")
    finally:
        if app:
            app.dispose()
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=:d"),
                {"d": database},
            )
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
        admin.dispose()


def test_accepted_02b_issued_journey_uses_optimized_preparation(contextual_fixture):
    import importlib.util
    import json
    import tarfile
    import tempfile
    from pathlib import Path

    from test_contextual_facet_journeys import call

    from search_platform.contracts.contextual_facets import ContextualFirst
    from search_platform.tenancy.authentication import verify_bearer

    f = contextual_fixture
    with tarfile.open("docs/implementation/03-evidence/accepted-02b-source.tar.gz") as archive:
        member = archive.extractfile("src/search_platform/search/contextual.py")
        assert member is not None
        source = member.read()
    with tempfile.TemporaryDirectory(prefix="impl03-issued-") as directory:
        path = Path(directory, "accepted_contextual.py")
        path.write_bytes(source)
        spec = importlib.util.spec_from_file_location("accepted_contextual", path)
        assert spec and spec.loader
        legacy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(legacy)
        app = f["client"].app.state
        identity = verify_bearer("Bearer " + f["tokens"][0], app.settings)
        first = json.loads(
            legacy.run(
                app.engine,
                app.search_engine,
                app.settings,
                identity,
                ContextualFirst(
                    q="shared", size=1, explore_facets=True, grouping="canonical_group"
                ),
            )
        )
    result = call(f, "/v2/search", {"cursor": first["next_cursor"]})
    assert result.status_code == 200, result.text
    assert result.json()["facets"] == first["facets"]
    assert result.json()["item_total"] == first["item_total"]
    from search_platform.search.contextual import decode

    token_hash = decode(first["context"]["token"], "context", app.settings)[0]
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.indexed_search_session SET created_at=clock_timestamp()-interval '100 seconds',expires_at=clock_timestamp()-interval '1 second' WHERE token_hash=:token"
            ),
            {"token": token_hash},
        )
    with f["runtime"].begin() as c:
        prepared = c.execute(
            text("SELECT platform.prepare_contextual_request(:t,:s,:p,:v,:token,1,true,true,1)"),
            {
                "t": identity.tenant_id,
                "s": identity.source_id,
                "p": identity.sub,
                "v": identity.credential_version,
                "token": token_hash,
            },
        ).scalar_one()
    assert prepared["valid"] and prepared["session"]["live"] is False
    assert "group_limit" not in prepared
    assert call(f, "/v2/search", {"cursor": first["next_cursor"]}).status_code == 410
    assert (
        call(f, "/v2/search/contexts/release", {"context": first["context"]["token"]}).status_code
        == 204
    )


def test_live_v2_state_and_history_survive_0086_roundtrip(contextual_fixture, monkeypatch):
    from test_contextual_facet_journeys import call

    from search_platform.indexing.document import canonical_json

    f = contextual_fixture
    response = call(f, "/v2/search", {"q": "shared", "size": 1, "explore_facets": True})
    assert response.status_code == 200, response.text
    tables = (
        "tenant",
        "source_registration",
        "lexical_registry_revision",
        "lexical_registry_compilation",
        "contextual_facet_policy_revision",
        "contextual_facet_policy_head",
        "indexed_search_session",
        "indexed_search_boundary",
        "indexed_search_group",
        "indexed_facet_boundary",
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
    # Migration 0094 added this nullable column after the 0085 fixture schema.
    for policy in rows["contextual_facet_policy_revision"]:
        assert policy.pop("restored_from_revision") is None
    database = "impl03_v2_roundtrip_" + uuid4().hex
    isolated = create_engine(f["admin"].url.set(database=database))
    config = Config("alembic.ini")
    try:
        with f["admin"].connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0085")
        with isolated.begin() as c:
            for table in tables:
                if table == "indexed_facet_boundary":
                    owner = rows["source_registration"][0]
                    assert c.execute(
                        text("SELECT platform.authenticate_source_context(:t,:s,:p,:v)"),
                        {
                            "t": owner["tenant_id"],
                            "s": owner["source_id"],
                            "p": owner["principal_id"],
                            "v": owner["credential_version"],
                        },
                    ).scalar_one()
                for value in rows[table]:
                    c.execute(
                        text(
                            f"INSERT INTO platform.{table} SELECT * FROM jsonb_populate_record(NULL::platform.{table},CAST(:v AS jsonb))"
                        ),
                        {"v": canonical_json(value)},
                    )
        command.upgrade(config, "0086")
        command.downgrade(config, "0085")
        with isolated.connect() as c:
            for table in tables:
                restored = list(
                    c.execute(
                        text(f"SELECT to_jsonb(r) FROM platform.{table} r WHERE tenant_id=:t"),
                        {"t": f["tenants"][0]},
                    ).scalars()
                )
                assert restored == rows[table], table
    finally:
        isolated.dispose()
        with f["admin"].connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=:d"),
                {"d": database},
            )
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
