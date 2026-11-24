"""Additive 0092 policy versions, unchanged old bytes/ACLs and guarded rollback."""

import os
from time import time
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_protected_identifier_migration import registry

from search_platform.configuration import contextual_facets_store
from search_platform.contracts.contextual_facets import (
    ContextualFacetPolicy,
    PolicyPublication,
    QueryAliasRule,
)
from search_platform.infrastructure.local_provision import provision
from search_platform.tenancy.authentication import Claims

pytestmark = pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")


def _state(connection):
    return {
        "rows": connection.execute(
            text(
                "SELECT to_jsonb(r)::text FROM platform.contextual_facet_policy_revision r ORDER BY revision"
            )
        ).all(),
        "head": connection.execute(
            text("SELECT to_jsonb(h)::text FROM platform.contextual_facet_policy_head h")
        ).all(),
        "table_security": connection.execute(
            text("""SELECT relname,relrowsecurity,relforcerowsecurity,relacl::text
          FROM pg_class WHERE relnamespace='platform'::regnamespace
            AND relname IN ('contextual_facet_policy_revision','contextual_facet_policy_head') ORDER BY relname""")
        ).all(),
        "validator": connection.execute(
            text("""SELECT pg_get_functiondef(oid),prosecdef,proconfig,proacl::text
          FROM pg_proc WHERE oid='platform.validate_contextual_operation(uuid,jsonb)'::regprocedure""")
        ).one(),
    }


def _constraints(connection):
    return connection.execute(
        text("""SELECT conname,pg_get_constraintdef(oid) FROM pg_constraint
      WHERE conrelid='platform.contextual_facet_policy_revision'::regclass ORDER BY conname""")
    ).all()


def test_0092_preserves_legacy_bytes_authority_and_roundtrips(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "p2_alias_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0091")
        principal, version = provision(isolated, "alias-migration-owner", "source")
        now = int(time())
        claims = Claims(
            sub=principal,
            tenant_id="alias-migration-owner",
            source_id="source",
            credential_version=version,
            iat=now,
            nbf=now,
            exp=now + 900,
        )
        compilation = registry(
            isolated,
            claims,
            "alias-registry",
            [{"name": "title", "path": "title", "type": "text", "searchable": True}],
        )
        legacy = ContextualFacetPolicy(
            schema_version="1.0",
            compilation_id="alias-registry",
            compiled_semantic_digest=compilation.compiled_semantic_digest,
            revision=1,
            global_facets=[],
            default_global_facets=[],
        )
        published = contextual_facets_store.publish(
            isolated,
            claims,
            PolicyPublication(
                publication_id="legacy",
                expected_head_revision=None,
                candidate=legacy,
            ),
            "alias-migration",
        )
        with isolated.connect() as connection:
            initial = _state(connection)
            constraints = _constraints(connection)
        for _ in range(2):
            command.upgrade(config, "0092")
            with isolated.connect() as connection:
                assert _state(connection) == initial
                assert (
                    connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    == "0092"
                )
            assert (
                contextual_facets_store.read(isolated, claims, "alias-registry").policy_digest
                == published.policy_digest
            )
            command.downgrade(config, "0091")
            with isolated.connect() as connection:
                assert _state(connection) == initial
                assert _constraints(connection) == constraints
        command.upgrade(config, "0092")
        candidate = legacy.model_copy(
            update={
                "schema_version": "1.1",
                "revision": 2,
                "query_aliases": [
                    QueryAliasRule(id="reviewed", source="مشترک", alternatives=["shared"])
                ],
            }
        )
        aliases = contextual_facets_store.publish(
            isolated,
            claims,
            PolicyPublication(
                publication_id="reviewed",
                expected_head_revision=1,
                candidate=candidate,
            ),
            "alias-migration",
        )
        assert aliases.compiler_version == "1.1"
        assert aliases.bundle["normalized"]["query_aliases"][0]["source"] == "مشترک"
        assert (
            contextual_facets_store.read(isolated, claims, "alias-registry").policy_digest
            == aliases.policy_digest
        )
        assert (
            contextual_facets_store.read(isolated, claims, "alias-registry", 1).policy_digest
            == published.policy_digest
        )
        with pytest.raises(
            DBAPIError, match="Remove reviewed alias policy revisions before downgrade"
        ):
            command.downgrade(config, "0091")
        with isolated.begin() as connection:
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "0092"
            )
            # The prior constraints allowed only1.0; the new check also binds
            # each stored schema/compiler version to its immutable JSON bundle.
            for statement in (
                "UPDATE platform.contextual_facet_policy_revision SET compiler_version='1.0' WHERE revision=2",
                "UPDATE platform.contextual_facet_policy_revision SET bundle=bundle-'compiler_version' WHERE revision=2",
            ):
                with pytest.raises(DBAPIError), connection.begin_nested():
                    connection.execute(text(statement))
            connection.execute(
                text("""UPDATE platform.contextual_facet_policy_head
              SET revision=1,policy_digest=:digest WHERE tenant_id='alias-migration-owner'"""),
                {"digest": published.policy_digest},
            )
            connection.execute(
                text("DELETE FROM platform.contextual_facet_policy_revision WHERE revision=2")
            )
        command.downgrade(config, "0091")
        with isolated.connect() as connection:
            assert _state(connection) == initial
            assert _constraints(connection) == constraints
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
