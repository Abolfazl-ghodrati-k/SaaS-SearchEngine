"""0094 preserves policy bytes, restricts tenant decisions and protects restore binding."""

import os
from time import time
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_protected_identifier_migration import registry

from search_platform.configuration.contextual_facets_store import publish
from search_platform.contracts.contextual_facets import ContextualFacetPolicy, PolicyPublication
from search_platform.infrastructure.local_provision import provision
from search_platform.tenancy.authentication import Claims

pytestmark = pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")


def _existing(connection):
    return {
        "policies": connection.execute(
            text("""SELECT tenant_id,compilation_id,revision,bundle::text,policy_digest
          FROM platform.contextual_facet_policy_revision ORDER BY revision""")
        ).all(),
        "security": connection.execute(
            text("""SELECT relname,relrowsecurity,relforcerowsecurity,relacl::text
          FROM pg_class WHERE relnamespace='platform'::regnamespace AND relname IN
            ('contextual_facet_policy_revision','contextual_facet_policy_head') ORDER BY relname""")
        ).all(),
        "validator": connection.execute(
            text("""SELECT pg_get_functiondef(oid),prosecdef,proconfig,proacl::text
          FROM pg_proc WHERE oid='platform.validate_contextual_operation(uuid,jsonb)'::regprocedure""")
        ).one(),
    }


def test_0094_preserves_policy_authority_and_guards_durable_review_history(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "p2_alias_lifecycle_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0093")
        principal, version = provision(isolated, "alias-lifecycle", "source")
        now = int(time())
        claims = Claims(
            sub=principal,
            tenant_id="alias-lifecycle",
            source_id="source",
            credential_version=version,
            iat=now,
            nbf=now,
            exp=now + 900,
        )
        compilation = registry(
            isolated,
            claims,
            "lifecycle-registry",
            [{"name": "title", "path": "title", "type": "text", "searchable": True}],
        )
        candidate = ContextualFacetPolicy(
            schema_version="1.0",
            compilation_id="lifecycle-registry",
            compiled_semantic_digest=compilation.compiled_semantic_digest,
            revision=1,
            global_facets=[],
            default_global_facets=[],
        )
        publish(
            isolated,
            claims,
            PolicyPublication(
                publication_id="initial", expected_head_revision=None, candidate=candidate
            ),
            "migration",
        )
        with isolated.connect() as connection:
            original = _existing(connection)
        for _ in range(2):
            command.upgrade(config, "0094")
            with isolated.connect() as connection:
                assert _existing(connection) == original
                assert connection.execute(
                    text("""SELECT relrowsecurity,relforcerowsecurity
                  FROM pg_class WHERE oid='platform.alias_suggestion_decision'::regclass""")
                ).one() == (True, True)
                for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    assert connection.execute(
                        text(
                            "SELECT has_table_privilege('search_app','platform.alias_suggestion_decision',:p)"
                        ),
                        {"p": privilege},
                    ).scalar_one()
                    assert not connection.execute(
                        text(
                            "SELECT has_table_privilege('search_worker','platform.alias_suggestion_decision',:p)"
                        ),
                        {"p": privilege},
                    ).scalar_one()
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.contextual_facet_policy_revision WHERE restored_from_revision IS NOT NULL"
                        )
                    ).scalar_one()
                    == 0
                )
            command.downgrade(config, "0093")
            with isolated.connect() as connection:
                assert _existing(connection) == original
        command.upgrade(config, "0094")
        with isolated.begin() as connection:
            connection.execute(
                text("""INSERT INTO platform.alias_suggestion_decision
              (tenant_id,suggestion_id,compilation_id,decision,principal_id,source_id)
              VALUES('alias-lifecycle','catalog_review','lifecycle-registry','dismissed',:p,'source')"""),
                {"p": principal},
            )
        with pytest.raises(
            DBAPIError, match="Preserve alias review lifecycle history before downgrade"
        ):
            command.downgrade(config, "0093")
        with isolated.begin() as connection:
            connection.execute(text("DELETE FROM platform.alias_suggestion_decision"))
        publish(
            isolated,
            claims,
            PolicyPublication(
                publication_id="restored",
                expected_head_revision=1,
                candidate=candidate.model_copy(update={"revision": 2}),
            ),
            "migration",
        )
        with isolated.begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.contextual_facet_policy_revision SET restored_from_revision=1 WHERE revision=2"
                )
            )
            for invalid in (0, 2, 3):
                with pytest.raises(DBAPIError), connection.begin_nested():
                    connection.execute(
                        text(
                            "UPDATE platform.contextual_facet_policy_revision SET restored_from_revision=:r WHERE revision=2"
                        ),
                        {"r": invalid},
                    )
        with pytest.raises(
            DBAPIError, match="Preserve alias review lifecycle history before downgrade"
        ):
            command.downgrade(config, "0093")
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
