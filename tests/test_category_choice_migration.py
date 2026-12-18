"""Only a member of the saved meanings plan can narrow a V2 search."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_category_discovery import populated, variants
from test_category_ranking import select
from test_category_ranking_migration import validate
from test_protected_identifier_migration import function_state
from test_query_correction_migration import _bytes, _seed

from search_platform.contracts.contextual_facets import ContextualFirst


@pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")
def test_category_choice_upgrade_authority_and_rollback(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    name = "p5_choice_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=name))
    cfg = Config("alembic.ini")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(cfg, "0112")
        gen, operation = _seed(isolated)
        bundle = populated(
            ("قلم مو", "قلم لمسی"),
            variants(1, "قلم مو", 3) + variants(2, "قلم لمسی", 7),
            tenant="correction-owner",
        )
        raw = select(bundle, ContextualFirst(q="قلم")).model_dump(mode="json")
        assert raw["schema_version"] == "category-meanings-1"
        raw["binding"]["scope"]["generation_id"] = str(gen)
        operation["normalized"].update(q="قلم", category_choice="node-2")
        binding = operation["policy_binding"]
        ranked = binding | {"category_ranking": raw}
        selected = operation | {"policy_binding": ranked}
        assert not validate(isolated, gen, selected)
        with isolated.connect() as c:
            original, old_bytes = function_state(c), _bytes(c)
        command.upgrade(cfg, "0113")
        with isolated.connect() as c:
            assert function_state(c)[1:] == original[1:]
            assert old_bytes == _bytes(c)
        assert validate(isolated, gen, selected)
        assert not validate(isolated, gen, operation)
        assert not validate(isolated, gen, selected, source="other")
        for choice in ("outside", None, ["node-2"], 2):
            request = selected["normalized"] | {"category_choice": choice}
            assert not validate(isolated, gen, selected | {"normalized": request})
        legacy = raw | {
            "schema_version": "category-priority-1",
            "category_ids": sorted(raw["category_ids"]),
        }
        priority = selected | {"policy_binding": binding | {"category_ranking": legacy}}
        assert not validate(isolated, gen, priority)
        del priority["normalized"]["category_choice"]
        assert validate(isolated, gen, priority)
        with isolated.begin() as c:
            c.execute(
                text("""UPDATE platform.indexed_search_session SET contextual_request=
                contextual_request || jsonb_build_object('category_choice','node-2')""")
            )
        with pytest.raises(DBAPIError, match="Drain category choice"):
            command.downgrade(cfg, "0112")
        with isolated.begin() as c:
            c.execute(
                text("""UPDATE platform.indexed_search_session SET contextual_request=
                contextual_request-'category_choice'""")
            )
        command.downgrade(cfg, "0112")
        with isolated.connect() as c:
            assert function_state(c) == original
            assert _bytes(c) == old_bytes
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
