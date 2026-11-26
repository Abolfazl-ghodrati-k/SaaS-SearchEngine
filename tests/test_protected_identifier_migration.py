"""Real 0090/0091 authority, byte-preserving upgrade, privileges and rollback guards."""

import copy
import json
import os
from datetime import datetime, timedelta, timezone
from time import time
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from search_platform.configuration import (
    contextual_facets_store,
    generation_construction,
    generation_planning,
    lexical_registry_activation_store,
    lexical_registry_compilation_store,
    lexical_registry_store,
    serving_compatibility,
)
from search_platform.contracts.contextual_facets import (
    ContextualFacetPolicy,
    ContextualFirst,
    PolicyPublication,
)
from search_platform.contracts.generation_planning import GenerationPlanRequest
from search_platform.contracts.lexical_registry import (
    LexicalRegistryActivationRequest,
    LexicalRegistryCandidate,
    LexicalRegistryCompilationRequest,
    LexicalRegistryPublicationRequest,
)
from search_platform.contracts.serving_baseline import ServingCompatibilityRequest
from search_platform.infrastructure.local_provision import provision
from search_platform.search.contextual_facets import resolve
from search_platform.tenancy.authentication import Claims

pytestmark = pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")
SIGNATURE = "platform.validate_contextual_operation(uuid,jsonb)"


def function_state(connection):
    return connection.execute(
        text("""SELECT pg_get_functiondef(oid),prosecdef,proconfig,proacl::text
          FROM pg_proc WHERE oid=CAST(:s AS regprocedure)"""),
        {"s": SIGNATURE},
    ).one()


def registry(engine, claims, identity, fields):
    candidate = LexicalRegistryCandidate(
        schema_version="1.0", registry_id=identity, revision=1, fields=fields
    )
    lexical_registry_store.publish(
        engine,
        claims,
        identity,
        LexicalRegistryPublicationRequest(
            publication_id="publish", expected_head_revision=None, candidate=candidate
        ),
        "migration-test",
    )
    return lexical_registry_compilation_store.create(
        engine,
        claims,
        identity,
        1,
        LexicalRegistryCompilationRequest(compilation_id=identity),
        "migration-test",
    )


@pytest.fixture(scope="module")
def protected_database():
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "p2_protected_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    with pytest.MonkeyPatch.context() as patch:
        try:
            with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
                c.execute(text(f'CREATE DATABASE "{database}"'))
            patch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
            command.upgrade(config, "0090")
            principal, version = provision(isolated, "protected-owner", "source")
            timestamp = int(time())
            claims = Claims(
                sub=principal,
                tenant_id="protected-owner",
                source_id="source",
                credential_version=version,
                iat=timestamp,
                nbf=timestamp,
                exp=timestamp + 900,
            )
            fields = [
                {"name": "title", "path": "title", "type": "text", "searchable": True},
                {"name": "item", "path": "item_id", "type": "keyword", "filterable": True},
                {"name": "sku", "path": "identifiers", "type": "keyword", "searchable": True},
                {"name": "model", "path": "model_id", "type": "keyword", "searchable": True},
                {"name": "brand", "path": "brand_id", "type": "keyword", "filterable": True},
                {
                    "name": "category",
                    "path": "category_direct_ids",
                    "type": "keyword",
                    "filterable": True,
                },
                {
                    "name": "seller",
                    "path": "offers.seller_id",
                    "type": "keyword",
                    "filterable": True,
                },
                {
                    "name": "color",
                    "path": "attributes.value_ids",
                    "type": "keyword",
                    "attribute_key": "color",
                    "filterable": True,
                },
            ]
            compiled = registry(isolated, claims, "identities", fields)
            # A valid name on a different compilation must never grant eligibility.
            registry(
                isolated,
                claims,
                "other-identities",
                [
                    fields[0],
                    {
                        "name": "other_model",
                        "path": "model_id",
                        "type": "keyword",
                        "searchable": True,
                    },
                ],
            )
            lexical_registry_activation_store.create(
                isolated,
                claims,
                "identities",
                LexicalRegistryActivationRequest(activation_id="activate", registry_revision=1),
                "migration-test",
            )
            serving_compatibility.create(
                isolated,
                claims,
                "identities",
                "activate",
                ServingCompatibilityRequest(
                    analysis_id="analysis", baseline_id=None, compilation_id="identities"
                ),
                "migration-test",
            )
            generation_planning.create(
                isolated,
                claims,
                "identities",
                "activate",
                GenerationPlanRequest(plan_id="plan", compatibility_analysis_id="analysis"),
                "migration-test",
            )
            generation = generation_construction.create(
                isolated, claims, "identities", "activate", "plan", "migration-test"
            )
            policy = contextual_facets_store.publish(
                isolated,
                claims,
                PolicyPublication(
                    publication_id="policy",
                    expected_head_revision=None,
                    candidate=ContextualFacetPolicy(
                        schema_version="1.0",
                        compilation_id="identities",
                        compiled_semantic_digest=compiled.compiled_semantic_digest,
                        revision=1,
                        global_facets=[],
                        default_global_facets=[],
                    ),
                ),
                "migration-test",
            )
            _, normalized, binding, _ = resolve(
                compiled.compiled_artifact, policy.bundle, ContextualFirst(q="unchanged", size=5)
            )
            now = datetime.now(timezone.utc)
            operation = {
                "kind": "contextual_first",
                "token": "a" * 64,
                "page": 0,
                "request": "b" * 64,
                "security": "c" * 64,
                "digest": compiled.compiled_semantic_digest,
                "version": 1,
                "epoch": 1,
                "pit": None,
                "now": now.isoformat(),
                "expiry": (now + timedelta(seconds=110)).isoformat(),
                "size": 5,
                "grouped": False,
                "limit": 16,
                "compilation": "identities",
                "policy_revision": 1,
                "policy_digest": policy.policy_digest,
                "normalized": normalized,
                "policy_binding": binding,
            }
            with isolated.begin() as c:
                original = function_state(c)
                c.execute(
                    text("""INSERT INTO platform.indexed_search_session
                    (tenant_id,source_id,token_hash,principal_id,credential_version,generation_id,generation_version,
                     generation_epoch,compiled_semantic_digest,request_hash,security_hash,pit_id,frozen_at,expires_at,
                     indexed_item_total,facet_snapshot,search_contract,contextual_compilation_id,
                     contextual_policy_revision,contextual_policy_digest,contextual_request,contextual_policy_binding)
                    VALUES('protected-owner','source',:token,:p,:v,:g,1,1,:digest,:request,:security,
                      'synthetic-preserved-pit',:now,:expiry,0,'{}','contextual-facets-v1','identities',1,
                      :policy_digest,CAST(:normalized AS jsonb),CAST(:policy_binding AS jsonb))"""),
                    {
                        **operation,
                        "p": principal,
                        "v": version,
                        "g": generation.generation_id,
                        "normalized": json.dumps(normalized),
                        "policy_binding": json.dumps(binding),
                    },
                )
                c.execute(
                    text("""INSERT INTO platform.search_request_lease
                    (token,tenant_id,source_id,principal_id,credential_version,expires_at,indexed_request,indexed_operation)
                    VALUES(:lease,'protected-owner','source',:p,:v,clock_timestamp()+interval '60 seconds',true,CAST(:o AS jsonb))"""),
                    {"lease": uuid4(), "p": principal, "v": version, "o": json.dumps(operation)},
                )
                old_session = c.execute(
                    text("SELECT to_jsonb(s) FROM platform.indexed_search_session s")
                ).scalar_one()
                old_bytes = c.execute(
                    text("SELECT contextual_request::text FROM platform.indexed_search_session")
                ).scalar_one()
                old_lease = c.execute(
                    text("SELECT indexed_operation::text FROM platform.search_request_lease")
                ).scalar_one()
            command.upgrade(config, "0091")
            yield {
                "engine": isolated,
                "config": config,
                "url": isolated.url.render_as_string(hide_password=False),
                "generation": generation.generation_id,
                "operation": operation,
                "original": original,
                "old_session": old_session,
                "old_bytes": old_bytes,
                "old_lease": old_lease,
            }
        finally:
            isolated.dispose()
            with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
                c.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
            admin.dispose()


def validate(fixture, operation, tenant="protected-owner"):
    with fixture["engine"].begin() as c:
        c.execute(text("SET LOCAL ROLE search_app"))
        c.execute(text("SELECT set_config('app.tenant_id',:tenant,true)"), {"tenant": tenant})
        return c.execute(
            text("SELECT platform.validate_contextual_operation(:g,CAST(:o AS jsonb))"),
            {"g": fixture["generation"], "o": json.dumps(operation)},
        ).scalar_one()


@pytest.mark.parametrize(
    "selectors",
    [
        [],
        [{"field": "sku", "value": "  MiXeD-ی۱۲ e\u0301  "}],
        [{"field": "item", "value": "raw-item"}],
        [{"field": "model", "value": "M-001"}],
        [{"field": "sku", "value": "sku"}, {"field": "model", "value": "model"}],
        [{"field": "sku", "value": "😀" * 128}],
        [{"field": "sku", "value": "a\u0085b\u200cb"}],
    ],
)
def test_pinned_identity_selectors_are_accepted(protected_database, selectors):
    operation = copy.deepcopy(protected_database["operation"])
    operation["normalized"]["protected_identifiers"] = selectors
    assert validate(protected_database, operation) is True


INVALID_SELECTORS = (
    [
        None,
        {},
        "sku",
        True,
        [None],
        ["sku"],
        [[]],
        [{"field": "sku"}],
        [{"value": "raw"}],
        [{"field": "sku", "value": "raw", "extra": True}],
        [{"field": 1, "value": "raw"}],
        [{"field": True, "value": "raw"}],
        [{"field": None, "value": "raw"}],
        [{"field": [], "value": "raw"}],
        [{"field": {}, "value": "raw"}],
        [{"field": "sku", "value": 1}],
        [{"field": "sku", "value": True}],
        [{"field": "sku", "value": None}],
        [{"field": "sku", "value": []}],
        [{"field": "sku", "value": {}}],
        [{"field": "sku", "value": ""}],
        [{"field": "sku", "value": "a" * 129}],
        [{"field": "sku", "value": "one"}, {"field": "sku", "value": "two"}],
        [{"field": f"field_{i}", "value": "raw"} for i in range(9)],
    ]
    + [
        [{"field": name, "value": "raw"}]
        for name in (
            "Sku",
            "sku.field",
            "",
            "a" * 65,
            "identifiers",
            "model_id",
            "item_id",
            "brand",
            "category",
            "seller",
            "color",
            "title",
            "other_model",
            "unregistered",
        )
    ]
    + [[{"field": "sku", "value": "a" + chr(code) + "b"}] for code in (*range(1, 32), 127)]
)


@pytest.mark.parametrize("selectors", INVALID_SELECTORS)
def test_invalid_or_nonidentity_selectors_are_rejected(protected_database, selectors):
    operation = copy.deepcopy(protected_database["operation"])
    operation["normalized"]["protected_identifiers"] = selectors
    assert validate(protected_database, operation) is False


def test_existing_closed_keys_policy_binding_and_tenant_guards_remain(protected_database):
    original = protected_database["operation"]
    assert validate(protected_database, original) is True
    assert validate(protected_database, original, tenant="another-owner") is False
    for key in original["normalized"]:
        changed = copy.deepcopy(original)
        changed["normalized"].pop(key)
        assert validate(protected_database, changed) is False, key
    for changed in [
        {**original, "compilation": "other-identities"},
        {**original, "policy_digest": "sha256:" + "0" * 64},
        {**original, "normalized": {**original["normalized"], "unexpected": []}},
    ]:
        assert validate(protected_database, changed) is False


@pytest.mark.parametrize(
    "changes",
    [
        {"indexed_type": "text"},
        {"path": "title"},
        {"path": "attributes.value_ids"},
        {"lexical_mode": "analyzed"},
        {"lexical_mode": None},
        {"searchable": False, "filterable": False},
        {"searchable": None, "filterable": None},
    ],
)
def test_descriptor_type_mode_and_capability_guards(protected_database, changes):
    f = protected_database
    operation = copy.deepcopy(f["operation"])
    operation["normalized"]["protected_identifiers"] = [{"field": "sku", "value": "raw"}]
    with f["engine"].connect() as c:
        transaction = c.begin()
        try:
            artifact = c.execute(
                text(
                    "SELECT compiled_artifact FROM platform.lexical_registry_compilation WHERE tenant_id='protected-owner' AND compilation_id='identities'"
                )
            ).scalar_one()
            next(field for field in artifact["registry_fields"] if field["name"] == "sku").update(
                changes
            )
            c.execute(
                text(
                    "UPDATE platform.lexical_registry_compilation SET compiled_artifact=CAST(:artifact AS jsonb) WHERE tenant_id='protected-owner' AND compilation_id='identities'"
                ),
                {"artifact": json.dumps(artifact)},
            )
            c.execute(text("SET LOCAL ROLE search_app"))
            c.execute(text("SELECT set_config('app.tenant_id','protected-owner',true)"))
            assert (
                c.execute(
                    text("SELECT platform.validate_contextual_operation(:g,CAST(:o AS jsonb))"),
                    {"g": f["generation"], "o": json.dumps(operation)},
                ).scalar_one()
                is False
            )
        finally:
            transaction.rollback()


def test_additive_upgrade_privileges_and_exact_roundtrip(protected_database, monkeypatch):
    f = protected_database
    monkeypatch.setenv("DATABASE_URL", f["url"])
    with f["engine"].begin() as c:
        installed = function_state(c)
        assert installed[1:] == f["original"][1:]
        assert installed[1] is False
        assert installed[2] == ["search_path=pg_catalog, pg_temp"]
        assert c.execute(
            text("SELECT has_function_privilege('search_app',CAST(:s AS regprocedure),'EXECUTE')"),
            {"s": SIGNATURE},
        ).scalar_one()
        assert not c.execute(
            text(
                "SELECT has_function_privilege('search_worker',CAST(:s AS regprocedure),'EXECUTE')"
            ),
            {"s": SIGNATURE},
        ).scalar_one()
        assert not c.execute(
            text(
                "SELECT has_table_privilege('search_app','platform.protected_identifier_previous_function','SELECT')"
            )
        ).scalar_one()
        assert not c.execute(
            text(
                "SELECT has_table_privilege('search_worker','platform.protected_identifier_previous_function','SELECT')"
            )
        ).scalar_one()
        assert (
            c.execute(
                text("SELECT contextual_request::text FROM platform.indexed_search_session")
            ).scalar_one()
            == f["old_bytes"]
        )
        assert (
            c.execute(
                text("SELECT indexed_operation::text FROM platform.search_request_lease")
            ).scalar_one()
            == f["old_lease"]
        )
        assert (
            c.execute(
                text("SELECT to_jsonb(s) FROM platform.indexed_search_session s")
            ).scalar_one()
            == f["old_session"]
        )
    for _ in range(2):
        command.downgrade(f["config"], "0090")
        with f["engine"].connect() as c:
            assert function_state(c) == f["original"]
            assert (
                c.execute(
                    text("SELECT contextual_request::text FROM platform.indexed_search_session")
                ).scalar_one()
                == f["old_bytes"]
            )
        operation = copy.deepcopy(f["operation"])
        operation["normalized"]["protected_identifiers"] = []
        assert validate(f, operation) is False
        assert validate(f, f["operation"]) is True
        command.upgrade(f["config"], "0091")
        assert validate(f, operation) is True


@pytest.mark.parametrize("resource", ["session", "expired_session", "lease", "expired_lease"])
def test_downgrade_refuses_stored_protected_capabilities(protected_database, monkeypatch, resource):
    f = protected_database
    monkeypatch.setenv("DATABASE_URL", f["url"])
    operation = copy.deepcopy(f["operation"])
    operation["normalized"]["protected_identifiers"] = [{"field": "sku", "value": "raw"}]
    with f["engine"].begin() as c:
        if "session" in resource:
            row = {
                **f["old_session"],
                "token_hash": "d" * 64,
                "contextual_request": operation["normalized"],
            }
            if resource.startswith("expired"):
                now = datetime.now(timezone.utc)
                row.update(
                    created_at=(now - timedelta(seconds=300)).isoformat(),
                    expires_at=(now - timedelta(seconds=200)).isoformat(),
                )
            c.execute(
                text(
                    "INSERT INTO platform.indexed_search_session SELECT * FROM jsonb_populate_record(NULL::platform.indexed_search_session,CAST(:row AS jsonb))"
                ),
                {"row": json.dumps(row)},
            )
        else:
            c.execute(
                text("""INSERT INTO platform.search_request_lease
              (token,tenant_id,source_id,principal_id,credential_version,expires_at,indexed_request,indexed_operation)
              VALUES(:lease,'protected-owner','source',:p,:v,:expiry,true,CAST(:operation AS jsonb))"""),
                {
                    "lease": uuid4(),
                    "p": f["old_session"]["principal_id"],
                    "v": f["old_session"]["credential_version"],
                    "expiry": datetime.now(timezone.utc)
                    + timedelta(seconds=-10 if resource.startswith("expired") else 60),
                    "operation": json.dumps(operation),
                },
            )
    try:
        with pytest.raises(DBAPIError, match="Drain protected identifier sessions and leases"):
            command.downgrade(f["config"], "0090")
        with f["engine"].connect() as c:
            assert c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0091"
    finally:
        with f["engine"].begin() as c:
            c.execute(
                text("DELETE FROM platform.indexed_search_session WHERE token_hash=:token"),
                {"token": "d" * 64},
            )
            c.execute(
                text(
                    "DELETE FROM platform.search_request_lease WHERE indexed_operation->'normalized' ? 'protected_identifiers'"
                )
            )
