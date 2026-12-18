"""Real 0107/0108 authority, byte preservation, grants and guarded rollback."""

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
from test_protected_identifier_migration import function_state
from test_query_correction_migration import _bytes, _seed

pytestmark = pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")


def validate(engine, generation, operation, *, source="source"):
    with engine.begin() as c:
        c.execute(text("SET LOCAL ROLE search_app"))
        c.execute(
            text(
                "SELECT set_config('app.tenant_id','correction-owner',true),set_config('app.source_id',:s,true)"
            ),
            {"s": source},
        )
        return c.execute(
            text("SELECT platform.validate_contextual_operation(:g,CAST(:o AS jsonb))"),
            {"g": generation, "o": json.dumps(operation)},
        ).scalar_one()


def test_0108_roundtrip_preserves_old_contexts_and_closes_category_plan_authority(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "p5_category_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0107")
        gen, operation = _seed(isolated)
        raw = json.loads(select(catalog("correction-owner")).model_dump_json())
        raw["binding"]["scope"]["generation_id"] = str(gen)
        raw["schema_version"] = "category-soft-1"
        raw["category_id"] = raw.pop("category_ids")[0]
        raw["weight"] = 0.1
        ranked = copy.deepcopy(operation)
        ranked["policy_binding"]["category_ranking"] = raw
        with isolated.connect() as c:
            original, old_bytes = function_state(c), _bytes(c)
        assert validate(isolated, gen, operation) is True
        assert validate(isolated, gen, ranked) is False
        for _ in range(2):
            command.upgrade(config, "0108")
            with isolated.connect() as c:
                assert function_state(c)[1:] == original[1:]
                assert _bytes(c) == old_bytes
                for role, expected in (("search_app", True), ("search_worker", False)):
                    assert (
                        c.execute(
                            text(
                                "SELECT has_function_privilege(:r,'platform.valid_category_ranking_plan(uuid,jsonb)','EXECUTE')"
                            ),
                            {"r": role},
                        ).scalar_one()
                        is expected
                    )
                    assert not c.execute(
                        text(
                            "SELECT has_table_privilege(:r,'platform.category_ranking_previous_function','SELECT')"
                        ),
                        {"r": role},
                    ).scalar_one()
            assert validate(isolated, gen, operation) is True
            assert validate(isolated, gen, ranked) is True
            assert validate(isolated, gen, ranked, source="foreign") is False
            for key, value in (
                ("weight", 0.100001),
                ("weight", -1),
                ("weight", "0.1"),
                ("proofs", []),
                ("proofs", {}),
                ("schema_version", "future"),
                ("resolver", {}),
                ("category_id", "wrong-leaf"),
                ("input_sha256", None),
                ("unknown", True),
            ):
                changed = copy.deepcopy(ranked)
                changed["policy_binding"]["category_ranking"][key] = value
                assert validate(isolated, gen, changed) is False
            for key, value in (
                ("tenant_id", "other"),
                ("source_ids", ["other"]),
                ("generation_id", str(uuid4())),
                ("generation_epoch", 1.5),
            ):
                changed = copy.deepcopy(ranked)
                changed["policy_binding"]["category_ranking"]["binding"]["scope"][key] = value
                assert validate(isolated, gen, changed) is False
            for key, value in (
                ("category_scopes", ["explicit"]),
                ("grouping", "canonical_group"),
                ("text_mode", "phrase"),
                ("protected_identifiers", [{"field": "sku", "value": "ABC"}]),
            ):
                changed = copy.deepcopy(ranked)
                changed["normalized"][key] = value
                assert validate(isolated, gen, changed) is False
            command.downgrade(config, "0107")
            with isolated.connect() as c:
                assert function_state(c) == original and _bytes(c) == old_bytes
        command.upgrade(config, "0108")
        for resource in ("context", "lease"):
            with isolated.begin() as c:
                if resource == "context":
                    c.execute(
                        text(
                            "UPDATE platform.indexed_search_session SET contextual_policy_binding=jsonb_set(contextual_policy_binding,'{category_ranking}',CAST(:p AS jsonb))"
                        ),
                        {"p": json.dumps(raw)},
                    )
                else:
                    c.execute(
                        text(
                            "UPDATE platform.search_request_lease SET indexed_operation=jsonb_set(indexed_operation,'{policy_binding,category_ranking}',CAST(:p AS jsonb))"
                        ),
                        {"p": json.dumps(raw)},
                    )
            with pytest.raises(DBAPIError, match="Drain category ranking"):
                command.downgrade(config, "0107")
            with isolated.begin() as c:
                assert (
                    c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    == "0108"
                )
                c.execute(
                    text(
                        "UPDATE platform.indexed_search_session SET contextual_policy_binding=contextual_policy_binding-'category_ranking'"
                    )
                )
                c.execute(
                    text(
                        "UPDATE platform.search_request_lease SET indexed_operation=indexed_operation#-'{policy_binding,category_ranking}'"
                    )
                )
        command.downgrade(config, "0107")
        with isolated.connect() as c:
            assert function_state(c) == original
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
