"""Strict correction contracts and additive, privilege-preserving SQL authority."""

import copy
import json
import os
from datetime import datetime, timedelta, timezone
from time import time
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_protected_identifier_migration import function_state, registry

from search_platform.configuration import (
    contextual_facets_store,
    generation_construction,
    generation_planning,
    lexical_registry_activation_store,
    serving_compatibility,
)
from search_platform.contracts.contextual_facets import (
    ContextualFacetPolicy,
    ContextualFirst,
    PolicyPublication,
    QueryCorrection,
)
from search_platform.contracts.generation_planning import GenerationPlanRequest
from search_platform.contracts.lexical_registry import LexicalRegistryActivationRequest
from search_platform.contracts.serving_baseline import ServingCompatibilityRequest
from search_platform.infrastructure.local_provision import provision
from search_platform.search.contextual_facets import resolve
from search_platform.tenancy.authentication import Claims

SIGNATURE = "platform.validate_contextual_operation(uuid,jsonb)"


def test_opt_in_preserves_original_request_bytes_and_response_consistency():
    original = ContextualFirst(q="phone").model_dump_json()
    assert ContextualFirst(q="phone", suggest_corrections=False).model_dump_json() == original
    assert "suggest_corrections" not in original
    assert ContextualFirst(q="phone", suggest_corrections=True).model_dump()["suggest_corrections"]
    suggestion = {"q": "phone", "original": "phoen", "replacement": "phone"}
    assert (
        QueryCorrection(
            status="suggested", reason="unique_single_edit", suggestions=[suggestion]
        ).automatic
        is False
    )
    assert QueryCorrection(status="abstained", reason="no_candidate", suggestions=[])
    for changes in (
        {"status": "abstained"},
        {"reason": "no_candidate"},
        {"suggestions": []},
        {"suggestions": [suggestion, suggestion]},
        {"suggestions": [{**suggestion, "replacement": "phoen"}]},
        {"automatic": True},
    ):
        with pytest.raises(ValidationError):
            QueryCorrection.model_validate(
                {
                    "status": "suggested",
                    "reason": "unique_single_edit",
                    "suggestions": [suggestion],
                    **changes,
                }
            )


@pytest.mark.parametrize("value", [None, 0, 1, "true", "false", [], {}])
def test_correction_request_rejects_coerced_booleans(value):
    with pytest.raises(ValidationError):
        ContextualFirst(q="phone", suggest_corrections=value)


def _seed(engine):
    principal, version = provision(engine, "correction-owner", "source")
    now = int(time())
    claims = Claims(
        sub=principal,
        tenant_id="correction-owner",
        source_id="source",
        credential_version=version,
        iat=now,
        nbf=now,
        exp=now + 900,
    )
    compilation = registry(
        engine,
        claims,
        "correction-registry",
        [{"name": "title", "path": "title", "type": "text", "searchable": True}],
    )
    lexical_registry_activation_store.create(
        engine,
        claims,
        "correction-registry",
        LexicalRegistryActivationRequest(activation_id="activate", registry_revision=1),
        "migration-test",
    )
    serving_compatibility.create(
        engine,
        claims,
        "correction-registry",
        "activate",
        ServingCompatibilityRequest(
            analysis_id="analysis", baseline_id=None, compilation_id="correction-registry"
        ),
        "migration-test",
    )
    generation_planning.create(
        engine,
        claims,
        "correction-registry",
        "activate",
        GenerationPlanRequest(plan_id="plan", compatibility_analysis_id="analysis"),
        "migration-test",
    )
    generation = generation_construction.create(
        engine, claims, "correction-registry", "activate", "plan", "migration-test"
    )
    policy = contextual_facets_store.publish(
        engine,
        claims,
        PolicyPublication(
            publication_id="policy",
            expected_head_revision=None,
            candidate=ContextualFacetPolicy(
                schema_version="1.0",
                compilation_id="correction-registry",
                compiled_semantic_digest=compilation.compiled_semantic_digest,
                revision=1,
                global_facets=[],
                default_global_facets=[],
            ),
        ),
        "migration-test",
    )
    _, normalized, binding, _ = resolve(
        compilation.compiled_artifact, policy.bundle, ContextualFirst(q="unchanged", size=5)
    )
    frozen = datetime.now(timezone.utc)
    operation = {
        "kind": "contextual_first",
        "token": "a" * 64,
        "page": 0,
        "request": "b" * 64,
        "security": "c" * 64,
        "digest": compilation.compiled_semantic_digest,
        "version": 1,
        "epoch": 1,
        "pit": None,
        "now": frozen.isoformat(),
        "expiry": (frozen + timedelta(seconds=110)).isoformat(),
        "size": 5,
        "grouped": False,
        "limit": 16,
        "compilation": "correction-registry",
        "policy_revision": 1,
        "policy_digest": policy.policy_digest,
        "normalized": normalized,
        "policy_binding": binding,
    }
    with engine.begin() as c:
        c.execute(
            text("""INSERT INTO platform.indexed_search_session
              (tenant_id,source_id,token_hash,principal_id,credential_version,generation_id,
               generation_version,generation_epoch,compiled_semantic_digest,request_hash,
               security_hash,pit_id,frozen_at,expires_at,indexed_item_total,facet_snapshot,
               search_contract,contextual_compilation_id,contextual_policy_revision,
               contextual_policy_digest,contextual_request,contextual_policy_binding)
              VALUES('correction-owner','source',:token,:p,:v,:g,1,1,:digest,:request,:security,
               'synthetic-preserved-pit',:now,:expiry,0,'{}','contextual-facets-v1',
               'correction-registry',1,:policy_digest,CAST(:normalized AS jsonb),
               CAST(:binding AS jsonb))"""),
            {
                **operation,
                "p": principal,
                "v": version,
                "g": generation.generation_id,
                "normalized": json.dumps(normalized),
                "binding": json.dumps(binding),
            },
        )
        c.execute(
            text("""INSERT INTO platform.search_request_lease
              (token,tenant_id,source_id,principal_id,credential_version,expires_at,
               indexed_request,indexed_operation)
              VALUES(:lease,'correction-owner','source',:p,:v,
               clock_timestamp()+interval '60 seconds',true,CAST(:o AS jsonb))"""),
            {"lease": uuid4(), "p": principal, "v": version, "o": json.dumps(operation)},
        )
    return generation.generation_id, operation


def _bytes(connection):
    return (
        connection.execute(
            text("SELECT contextual_request::text FROM platform.indexed_search_session")
        ).all(),
        connection.execute(
            text("SELECT indexed_operation::text FROM platform.search_request_lease")
        ).all(),
        connection.execute(
            text("SELECT bundle::text FROM platform.contextual_facet_policy_revision")
        ).all(),
    )


def _validate(engine, generation, operation, tenant="correction-owner"):
    with engine.begin() as c:
        c.execute(text("SET LOCAL ROLE search_app"))
        c.execute(text("SELECT set_config('app.tenant_id',:tenant,true)"), {"tenant": tenant})
        return c.execute(
            text("SELECT platform.validate_contextual_operation(:g,CAST(:o AS jsonb))"),
            {"g": generation, "o": json.dumps(operation)},
        ).scalar_one()


@pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")
def test_0096_authority_old_bytes_typed_boolean_and_exact_rollback(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    database = "p2_correction_migration_" + uuid4().hex
    isolated = create_engine(admin.url.set(database=database))
    config = Config("alembic.ini")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{database}"'))
        monkeypatch.setenv("DATABASE_URL", isolated.url.render_as_string(hide_password=False))
        command.upgrade(config, "0095")
        generation, operation = _seed(isolated)
        with isolated.connect() as c:
            original = function_state(c)
            old_bytes = _bytes(c)
        for _ in range(2):
            command.upgrade(config, "0096")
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
                            "SELECT has_table_privilege(:role,'platform.query_correction_previous_function','SELECT')"
                        ),
                        {"role": role},
                    ).scalar_one()
            assert _validate(isolated, generation, operation) is True
            assert _validate(isolated, generation, operation, "foreign-tenant") is False
            for value in (True, False, None, 0, 1, "true", [], {}):
                changed = copy.deepcopy(operation)
                changed["normalized"]["suggest_corrections"] = value
                assert _validate(isolated, generation, changed) is isinstance(value, bool)
            changed = copy.deepcopy(operation)
            changed["normalized"]["unknown_correction_key"] = True
            assert _validate(isolated, generation, changed) is False
            command.downgrade(config, "0095")
            with isolated.connect() as c:
                assert function_state(c) == original
                assert _bytes(c) == old_bytes
            changed = copy.deepcopy(operation)
            changed["normalized"]["suggest_corrections"] = False
            assert _validate(isolated, generation, changed) is False
        command.upgrade(config, "0096")
        for resource in ("session", "expired_session", "lease", "expired_lease"):
            with isolated.begin() as c:
                if "session" in resource:
                    c.execute(
                        text("""UPDATE platform.indexed_search_session
                      SET contextual_request=contextual_request||
                        jsonb_build_object('suggest_corrections',true)""")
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
                        '{normalized,suggest_corrections}',to_jsonb(false))""")
                    )
                    if resource.startswith("expired"):
                        c.execute(
                            text("""UPDATE platform.search_request_lease
                          SET expires_at=clock_timestamp()-interval '1 second'""")
                        )
            with pytest.raises(DBAPIError, match="Drain correction suggestion sessions and leases"):
                command.downgrade(config, "0095")
            with isolated.begin() as c:
                assert (
                    c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    == "0096"
                )
                c.execute(
                    text("""UPDATE platform.indexed_search_session
                  SET contextual_request=contextual_request-'suggest_corrections'""")
                )
                c.execute(
                    text("""UPDATE platform.search_request_lease
                  SET indexed_operation=indexed_operation#-'{normalized,suggest_corrections}'""")
                )
        command.downgrade(config, "0095")
        with isolated.connect() as c:
            assert function_state(c) == original
    finally:
        isolated.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()
