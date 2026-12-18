"""Priority authority, backwards-compatible soft contexts and exact rollback."""

import copy
import json
import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_category_lexical_resolver import catalog
from test_category_ranking import select
from test_category_ranking_migration import validate
from test_query_correction_migration import _bytes, _seed

pytestmark = pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")


def helper_state(c):
    return c.execute(
        text("""SELECT pg_get_functiondef(oid),prosecdef,proconfig,proacl::text
        FROM pg_proc WHERE oid='platform.valid_category_ranking_plan(uuid,jsonb)'::regprocedure""")
    ).one()


def test_0109_accepts_bounded_priority_and_preserves_legacy_bytes_and_rollback(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "p5_priority_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0108")
        gen, operation = _seed(isolated)
        raw = json.loads(select(catalog("correction-owner")).model_dump_json())
        raw["binding"]["scope"]["generation_id"] = str(gen)
        ranked = copy.deepcopy(operation)
        ranked["policy_binding"]["category_ranking"] = raw
        legacy = copy.deepcopy(raw)
        legacy.update(
            schema_version="category-soft-1", category_id=legacy.pop("category_ids")[0], weight=0.1
        )
        legacy["proofs"].sort(key=lambda p: p["category_id"] == legacy["category_id"])
        old = copy.deepcopy(operation)
        old["policy_binding"]["category_ranking"] = legacy
        assert validate(isolated, gen, old) is True
        assert validate(isolated, gen, ranked) is False
        with isolated.connect() as c:
            original, before = helper_state(c), _bytes(c)
        command.upgrade(config, "0109")
        with isolated.connect() as c:
            assert helper_state(c)[1:] == original[1:]
            assert _bytes(c) == before
            assert not c.execute(
                text(
                    "SELECT has_table_privilege('search_app','platform.category_priority_previous_function','SELECT')"
                )
            ).scalar_one()
            assert not c.execute(
                text(
                    "SELECT has_function_privilege('search_worker','platform.valid_category_ranking_plan(uuid,jsonb)','EXECUTE')"
                )
            ).scalar_one()
        assert validate(isolated, gen, old) is True
        assert validate(isolated, gen, ranked) is True
        assert validate(isolated, gen, ranked, source="foreign") is False
        # Multiple known branches are one bounded intent; fabricated members are rejected.
        many = copy.deepcopy(ranked)
        many["policy_binding"]["category_ranking"]["category_ids"] = [
            p["category_id"] for p in raw["proofs"]
        ]
        assert validate(isolated, gen, many) is True
        for key, value in (
            ("weight", 0.1),
            ("weight", 1.01),
            ("category_ids", []),
            ("category_ids", ["unknown"]),
            ("category_ids", ["sneakers"] * 2),
            ("category_ids", "sneakers"),
            ("proofs", []),
            ("category_id", "sneakers"),
        ):
            changed = copy.deepcopy(ranked)
            changed["policy_binding"]["category_ranking"][key] = value
            assert validate(isolated, gen, changed) is False
        with isolated.begin() as c:
            c.execute(
                text(
                    "UPDATE platform.indexed_search_session SET contextual_policy_binding=jsonb_set(contextual_policy_binding,'{category_ranking}',CAST(:p AS jsonb))"
                ),
                {"p": json.dumps(raw)},
            )
        with pytest.raises(DBAPIError, match="Drain category priority"):
            command.downgrade(config, "0108")
        with isolated.begin() as c:
            c.execute(
                text(
                    "UPDATE platform.indexed_search_session SET contextual_policy_binding=jsonb_set(contextual_policy_binding,'{category_ranking}',CAST(:p AS jsonb))"
                ),
                {"p": json.dumps(legacy)},
            )
        command.downgrade(config, "0108")
        with isolated.connect() as c:
            assert helper_state(c) == original
        assert validate(isolated, gen, old) is True
        assert validate(isolated, gen, ranked) is False
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
