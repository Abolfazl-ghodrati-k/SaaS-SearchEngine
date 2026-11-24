"""V2 matching contracts and privilege-preserving, reversible SQL authority."""

import copy
import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_protected_identifier_migration import function_state
from test_query_correction_migration import _bytes, _seed, _validate

from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.contracts.text_matching import TextMatching

SIGNATURE = "platform.validate_contextual_operation(uuid,jsonb)"
MODES = ("any_words", "all_words", "phrase", "last_prefix", "fuzzy")


def test_default_mode_preserves_request_bytes_and_v1_rejects_modes():
    original = ContextualFirst(q="shared phone").model_dump_json()
    assert "text_mode" not in original
    assert ContextualFirst(q="shared phone", text_mode="any_words").model_dump_json() == original
    for mode in MODES[1:]:
        request = ContextualFirst(q="shared phone", text_mode=mode)
        assert request.model_dump()["text_mode"] == mode
        with pytest.raises(ValidationError):
            ProfileSearchRequest.model_validate({"q": "shared phone", "text_mode": mode})


@pytest.mark.parametrize("value", [None, 0, 1, True, False, "", "PHRASE", "prefix", [], {}])
def test_mode_rejects_non_enum_values(value):
    with pytest.raises(ValidationError):
        ContextualFirst(q="shared phone", text_mode=value)


@pytest.mark.parametrize("mode", MODES[1:])
def test_nondefault_modes_require_one_to_eight_words(mode):
    for query in ("  ", "shared " * 9):
        with pytest.raises(ValidationError):
            ContextualFirst(q=query, text_mode=mode)
    assert ContextualFirst(q="shared " * 8, text_mode=mode)
    assert ContextualFirst(q="shared " * 9).text_mode == "any_words"


@pytest.mark.parametrize(
    "word",
    ["A5300", "128GB", "inch", "گیگابایت", "sh", "سامsung", "SKU-code", "école", "a" * 33],
)
def test_approximation_requires_eligible_words_and_never_coerces_codes(word):
    for mode in ("last_prefix", "fuzzy"):
        with pytest.raises(ValidationError):
            ContextualFirst(q=word, text_mode=mode)
    # A code before an eligible word retains its original span in the runtime compiler.
    assert ContextualFirst(q=f"{word} phone", text_mode="last_prefix")
    assert ContextualFirst(q=f"phone {word}", text_mode="fuzzy")


@pytest.mark.parametrize("word", ["Phone", "سامسونگ", "شیائومی", "a" * 32])
def test_approximation_accepts_bounded_latin_and_persian_words(word):
    for mode in ("last_prefix", "fuzzy"):
        assert ContextualFirst(q=word, text_mode=mode)


def test_approximation_rejects_protected_identifiers_but_strict_modes_keep_ranking():
    protected = [{"field": "sku", "value": "ORIGINAL-SKU"}]
    for mode in ("last_prefix", "fuzzy"):
        with pytest.raises(ValidationError, match="cannot use protected identifiers"):
            ContextualFirst(q="phone", text_mode=mode, protected_identifiers=protected)
    for mode in ("any_words", "all_words", "phrase"):
        request = ContextualFirst(q="phone", text_mode=mode, protected_identifiers=protected)
        assert request.protected_identifiers[0].value == "ORIGINAL-SKU"


def test_matching_metadata_is_closed_and_has_strict_alias_boolean():
    assert TextMatching(mode="phrase", aliases_applied=False, text_role="eligibility")
    assert TextMatching(mode="all_words", aliases_applied=True, text_role="ranking")
    for changes in (
        {"mode": "any_words"},
        {"aliases_applied": 0},
        {"aliases_applied": "false"},
        {"text_role": "filter"},
        {"unexpected": True},
    ):
        with pytest.raises(ValidationError):
            TextMatching.model_validate(
                {"mode": "phrase", "aliases_applied": False, "text_role": "eligibility", **changes}
            )


@pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")
def test_0097_authority_old_bytes_closed_enum_and_exact_rollback(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "p2_text_matching_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0096")
        generation, operation = _seed(isolated)
        with isolated.connect() as c:
            original = function_state(c)
            old_bytes = _bytes(c)
        for _ in range(2):
            command.upgrade(config, "0097")
            with isolated.connect() as c:
                installed = function_state(c)
                assert installed[1:] == original[1:]
                assert installed[1] is False
                assert installed[2] == ["search_path=pg_catalog, pg_temp"]
                assert _bytes(c) == old_bytes
                for role, granted in (("search_app", True), ("search_worker", False)):
                    assert (
                        c.execute(
                            text(
                                "SELECT has_function_privilege(:role,CAST(:s AS regprocedure),'EXECUTE')"
                            ),
                            {"role": role, "s": SIGNATURE},
                        ).scalar_one()
                        is granted
                    )
                    assert not c.execute(
                        text(
                            "SELECT has_table_privilege(:role,'platform.text_matching_previous_function','SELECT')"
                        ),
                        {"role": role},
                    ).scalar_one()
            assert _validate(isolated, generation, operation) is True
            assert _validate(isolated, generation, operation, "foreign-tenant") is False
            for value in (*MODES, None, 0, 1, True, False, "", "PHRASE", "prefix", [], {}):
                changed = copy.deepcopy(operation)
                changed["normalized"]["text_mode"] = value
                assert _validate(isolated, generation, changed) is (
                    isinstance(value, str) and value in MODES
                )
            changed = copy.deepcopy(operation)
            changed["normalized"].update(text_mode="phrase", suggest_corrections=True)
            assert _validate(isolated, generation, changed) is True
            changed["normalized"]["unknown_matching_key"] = True
            assert _validate(isolated, generation, changed) is False
            command.downgrade(config, "0096")
            with isolated.connect() as c:
                assert function_state(c) == original
                assert _bytes(c) == old_bytes
            changed = copy.deepcopy(operation)
            changed["normalized"]["text_mode"] = "any_words"
            assert _validate(isolated, generation, changed) is False
        command.upgrade(config, "0097")
        for resource in ("session", "expired_session", "lease", "expired_lease"):
            with isolated.begin() as c:
                if "session" in resource:
                    c.execute(
                        text("""UPDATE platform.indexed_search_session
                      SET contextual_request=contextual_request||
                        jsonb_build_object('text_mode','any_words')""")
                    )
                    if resource.startswith("expired"):
                        c.execute(
                            text("""UPDATE platform.indexed_search_session
                          SET created_at=clock_timestamp()-interval '300 seconds',
                              expires_at=clock_timestamp()-interval '200 seconds'""")
                        )
                else:
                    c.execute(
                        text("""UPDATE platform.search_request_lease
                      SET indexed_operation=jsonb_set(indexed_operation,
                        '{normalized,text_mode}',to_jsonb('phrase'::text))""")
                    )
                    if resource.startswith("expired"):
                        c.execute(
                            text("""UPDATE platform.search_request_lease
                          SET expires_at=clock_timestamp()-interval '1 second'""")
                        )
            with pytest.raises(DBAPIError, match="Drain text matching sessions and leases"):
                command.downgrade(config, "0096")
            with isolated.begin() as c:
                assert (
                    c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    == "0097"
                )
                c.execute(
                    text("""UPDATE platform.indexed_search_session
                  SET contextual_request=contextual_request-'text_mode'""")
                )
                c.execute(
                    text("""UPDATE platform.search_request_lease
                  SET indexed_operation=indexed_operation#-'{normalized,text_mode}'""")
                )
        command.downgrade(config, "0096")
        with isolated.connect() as c:
            assert function_state(c) == original
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
