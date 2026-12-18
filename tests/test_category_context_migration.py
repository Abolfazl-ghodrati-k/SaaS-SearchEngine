"""Title context plans retain the original tenant, proof and replay guards."""

import json
import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_category_discovery import populated, variants
from test_category_priority_migration import helper_state
from test_category_ranking import select
from test_category_ranking_migration import validate
from test_query_correction_migration import _bytes, _seed

from search_platform.contracts.contextual_facets import ContextualFirst


@pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")
def test_title_context_plan_upgrade_authority_and_rollback(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    name = "p5_title_context_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=name))
    cfg = Config("alembic.ini")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(cfg, "0113")
        gen, operation = _seed(isolated)
        bundle = populated(
            ("ادویه",),
            variants(1, "زعفران"),
            tenant="correction-owner",
        )
        raw = select(bundle, ContextualFirst(q="زعفرون")).model_dump(mode="json")
        assert raw["schema_version"] == "category-corrected-1"
        raw["binding"]["scope"]["generation_id"] = str(gen)
        operation["policy_binding"]["category_ranking"] = raw
        assert validate(isolated, gen, operation) is False
        with isolated.connect() as c:
            original, old_bytes = helper_state(c), _bytes(c)
        command.upgrade(cfg, "0114")
        with isolated.connect() as c:
            assert helper_state(c)[1:] == original[1:]
            assert old_bytes == _bytes(c)
        assert validate(isolated, gen, operation) is True
        assert validate(isolated, gen, operation, source="other") is False
        operation["policy_binding"]["category_ranking"] = raw | {
            "schema_version": "category-priority-4"
        }
        assert validate(isolated, gen, operation)
        for changes in (
            {"title_context": None},
            {"title_context": "کیسه  اب گرم"},
            {"title_context": "کیسه اب گرم طبی با یک دو سه چهار پنج"},
            {"title_context": "ک" * 65},
            {"modifier": "نارنجی"},
            {"title_context": "a1ی"},
            {"extra": 1},
            {"category_ids": ["other"]},
            {"weight": 0.5},
            {"schema_version": "category-priority-1"},
        ):
            operation["policy_binding"]["category_ranking"] = raw | changes
            assert validate(isolated, gen, operation) is False
        legacy = raw | {"schema_version": "category-priority-1"}
        del legacy["title_context"]
        operation["policy_binding"]["category_ranking"] = legacy
        assert validate(isolated, gen, operation)
        with isolated.begin() as c:
            c.execute(
                text(
                    "UPDATE platform.indexed_search_session SET contextual_policy_binding=jsonb_set(contextual_policy_binding,'{category_ranking}',CAST(:p AS jsonb))"
                ),
                {"p": json.dumps(raw)},
            )
        with pytest.raises(DBAPIError, match="Drain category title context"):
            command.downgrade(cfg, "0113")
        with isolated.begin() as c:
            c.execute(
                text(
                    "UPDATE platform.indexed_search_session SET contextual_policy_binding=jsonb_set(contextual_policy_binding,'{category_ranking}',CAST(:p AS jsonb))"
                ),
                {"p": json.dumps(legacy)},
            )
        command.downgrade(cfg, "0113")
        with isolated.connect() as c:
            assert helper_state(c) == original
        assert validate(isolated, gen, operation)
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
