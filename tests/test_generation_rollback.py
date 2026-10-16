import importlib.util
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_indexing import create_fixture_index, delete_fixture_indexes, generation
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_mutation_lifecycle import mutation
from test_plan_generation_activation import (
    pass_validation,
    request_activation,
    take_activation,
)
from test_plan_generation_catchup import mutate_and_project
from test_projection import projection as projection

from search_platform.configuration import compiled_index_construction
from search_platform.indexing import plan_activation, rollback
from search_platform.indexing.compiled_index import construction_body
from search_platform.indexing.generations import retire
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.projection.store import LeaseLost

ROLLBACKS = "/v1/generation-rollbacks"


def retained_target(fixture):
    target, created = pass_validation(fixture)
    assert request_activation(fixture).status_code == 202
    assert (
        plan_activation.process(fixture["worker"], fixture["adapter"], take_activation(fixture))
        == "active"
    )
    source = generation(fixture)
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            {"key": "index-generation:" + fixture["tenants"][0]},
        )
        connection.execute(
            text("""UPDATE platform.search_generation SET state='retained',
              version=version+1,retained_at=clock_timestamp()
              WHERE tenant_id=:tenant AND generation_id=:target AND state='active'"""),
            {"tenant": fixture["tenants"][0], "target": target["generation_id"]},
        )
        connection.execute(
            text("""UPDATE platform.search_generation SET state='active',
              version=version+1,activated_at=clock_timestamp()
              WHERE tenant_id=:tenant AND generation_id=:source AND state='building'"""),
            {"tenant": fixture["tenants"][0], "source": source},
        )
    return target, created, source


def request_rollback(fixture, target, rollback_id=None, *, index=0, extra=None):
    identifier = rollback_id or uuid4()
    body = {
        "rollback_id": str(identifier),
        "target_generation_id": str(target),
        **(extra or {}),
    }
    response = fixture["client"].post(
        ROLLBACKS,
        json=body,
        headers={**headers(fixture, index), "Idempotency-Key": str(identifier)},
    )
    return response, identifier


def get_rollback(fixture, rollback_id, *, index=0):
    return fixture["client"].get(f"{ROLLBACKS}/{rollback_id}", headers=headers(fixture, index))


def make_due(fixture, rollback_id=None):
    predicate = "" if rollback_id is None else " AND rollback_id=:rollback"
    params: dict[str, Any] = {"tenant": fixture["tenants"][0]}
    if rollback_id is not None:
        params["rollback"] = rollback_id
    with fixture["admin"].begin() as connection:
        connection.execute(
            text(
                """UPDATE platform.generation_rollback SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant AND status IN ('pending','retry_wait')"""
                + predicate
            ),
            params,
        )


def finish_rollback(fixture, rollback_id, *, limit=24, converge=None):
    for _ in range(limit):
        make_due(fixture, rollback_id)
        work = rollback.claim(fixture["worker"], fixture["tenants"][0], "rollback-worker", 30)
        assert work is not None
        result = rollback.process(fixture["worker"], fixture["adapter"], work)
        if converge is not None:
            converge(fixture)
        else:
            while index_work := claim_index(
                fixture["worker"], fixture["tenants"][0], "rollback-index", 30
            ):
                assert process_index(fixture["worker"], fixture["adapter"], index_work)
        if result in ("rolled_back", "invalidated", "failed"):
            return get_rollback(fixture, rollback_id).json()
    raise AssertionError("rollback did not terminate")


def expected_index_body(fixture, generation_id):
    with fixture["admin"].connect() as connection:
        target = (
            connection.execute(
                text("""SELECT * FROM platform.search_generation
                  WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": fixture["tenants"][0], "generation": generation_id},
            )
            .mappings()
            .one()
        )
        activation = rollback._prior_activation(connection, target)
        artifact, digest = rollback._provenance(connection, target, activation)
    return construction_body(artifact, compiled_index_construction._ownership(target, digest))


def test_rollback_is_durable_idempotent_and_canonically_caught_up(indexing):
    target, created, source = retained_target(indexing)
    deleted = mutate_and_project(
        indexing, mutation("delete", created, event="after-retention-delete")
    )
    response, rollback_id = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202, response.text
    first = response.json()
    assert first["status"] == "pending"
    assert first["source_generation_id"] == str(source)
    assert first["target_generation_id"] == target["generation_id"]
    assert first["applicability_boundary"][0]["mutation_revision"] == 2

    duplicate, _ = request_rollback(indexing, target["generation_id"], rollback_id)
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    conflict, _ = request_rollback(indexing, source, rollback_id)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    result = finish_rollback(indexing, rollback_id)
    assert result["status"] == "rolled_back"
    assert result["result_serving_fence"] is not None
    assert result["result_target_generation_version"] == first["target_generation_version"] + 1
    with indexing["admin"].connect() as connection:
        states = dict(
            connection.execute(
                text("""SELECT generation_id,state FROM platform.search_generation
                  WHERE tenant_id=:tenant AND generation_id IN (:source,:target)"""),
                {
                    "tenant": indexing["tenants"][0],
                    "source": source,
                    "target": target["generation_id"],
                },
            ).all()
        )
    assert states[UUID(target["generation_id"])] == "active"
    assert states[source] == "retained"
    stored = indexing["adapter"].get(
        UUID(target["generation_id"]), indexing["tenants"][0], "same-item"
    )
    assert stored is not None
    assert stored["_source"]["lifecycle"] == "tombstoned"
    assert stored["_source"]["incarnation"] == deleted["entity"]["incarnation"]

    replay, _ = request_rollback(indexing, target["generation_id"], rollback_id)
    assert replay.status_code == 200
    assert replay.json() == {**result, "duplicate": True}
    legacy, _ = request_rollback(indexing, source)
    assert legacy.status_code == 409
    assert legacy.json()["error"]["code"] == "LEGACY_ROLLBACK_NOT_SUPPORTED"


def test_closed_api_is_tenant_isolated_and_rejects_ineligible_targets(indexing):
    target, _, source = retained_target(indexing)
    response, rollback_id = request_rollback(
        indexing, target["generation_id"], extra={"tenant_id": indexing["tenants"][0]}
    )
    assert response.status_code == 400

    active, _ = request_rollback(indexing, source)
    assert active.status_code == 409
    assert active.json()["error"]["code"] == "GENERATION_NOT_RETAINED"
    building = generation(indexing)
    building_response, _ = request_rollback(indexing, building)
    assert building_response.status_code == 409
    assert building_response.json()["error"]["code"] == "GENERATION_NOT_RETAINED"
    retire(indexing["admin"], indexing["tenants"][0], building)
    retired_response, _ = request_rollback(indexing, building)
    assert retired_response.status_code == 409
    assert retired_response.json()["error"]["code"] == "GENERATION_NOT_RETAINED"
    cross, _ = request_rollback(indexing, target["generation_id"], index=1)
    assert cross.status_code == 404
    unknown, _ = request_rollback(indexing, uuid4())
    assert unknown.status_code == 404
    unauthorized = indexing["client"].post(
        ROLLBACKS,
        json={"rollback_id": str(uuid4()), "target_generation_id": target["generation_id"]},
        headers={"Authorization": f"Bearer {indexing['other']}"},
    )
    assert unauthorized.status_code == 403
    wrong_key = indexing["client"].post(
        ROLLBACKS,
        json={"rollback_id": str(uuid4()), "target_generation_id": target["generation_id"]},
        headers={**headers(indexing), "Idempotency-Key": str(uuid4())},
    )
    assert wrong_key.status_code == 400
    missing = get_rollback(indexing, rollback_id)
    assert missing.status_code == 404

    valid, valid_id = request_rollback(indexing, target["generation_id"])
    assert valid.status_code == 202
    assert get_rollback(indexing, valid_id, index=1).status_code == 404
    schema = indexing["client"].get("/openapi.json").json()
    request_schema = schema["components"]["schemas"]["GenerationRollbackRequest"]
    assert request_schema["additionalProperties"] is False


def test_drift_after_request_invalidates_without_serving(indexing):
    target, created, source = retained_target(indexing)
    response, rollback_id = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    mutate_and_project(
        indexing, mutation("patch", created, event="after-rollback-request", title="Later")
    )
    work = rollback.claim(indexing["worker"], indexing["tenants"][0], "rollback", 30)
    assert work is not None
    assert rollback.process(indexing["worker"], indexing["adapter"], work) == "invalidated"
    result = get_rollback(indexing, rollback_id).json()
    assert result["last_error_code"] == "ROLLBACK_APPLICABILITY_STALE"
    with indexing["admin"].connect() as connection:
        active = connection.execute(
            text("""SELECT generation_id FROM platform.search_generation
              WHERE tenant_id=:tenant AND state='active'"""),
            {"tenant": indexing["tenants"][0]},
        ).scalar_one()
    assert active == source


@pytest.mark.parametrize("change", ["authority_generation", "scope_epoch", "placement_epoch"])
def test_authority_and_placement_drift_invalidates(indexing, change):
    target, _, source = retained_target(indexing)
    response, rollback_id = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    with indexing["admin"].begin() as connection:
        if change == "placement_epoch":
            connection.execute(
                text("""UPDATE platform.tenant SET placement_epoch=placement_epoch+1
                  WHERE tenant_id=:tenant"""),
                {"tenant": indexing["tenants"][0]},
            )
        else:
            connection.execute(
                text(f"""UPDATE platform.ownership_scope SET {change}={change}+1
                  WHERE tenant_id=:tenant"""),
                {"tenant": indexing["tenants"][0]},
            )
    work = rollback.claim(indexing["worker"], indexing["tenants"][0], "rollback", 30)
    assert work is not None
    assert rollback.process(indexing["worker"], indexing["adapter"], work) == "invalidated"
    result = get_rollback(indexing, rollback_id).json()
    assert result["last_error_code"] == "ROLLBACK_APPLICABILITY_STALE"
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT generation_id FROM platform.search_generation
              WHERE tenant_id=:tenant AND state='active'"""),
            {"tenant": indexing["tenants"][0]},
        ).scalar_one() == UUID(str(source))


def test_recreated_incarnation_is_caught_up_before_rollback(indexing):
    target, created, _ = retained_target(indexing)
    deleted = mutate_and_project(indexing, mutation("delete", created, event="rollback-delete"))
    recreated = mutate_and_project(
        indexing,
        mutation("recreate", deleted, event="rollback-recreate", title="Current incarnation"),
    )
    response, rollback_id = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    assert finish_rollback(indexing, rollback_id)["status"] == "rolled_back"
    stored = indexing["adapter"].get(
        UUID(target["generation_id"]), indexing["tenants"][0], "same-item"
    )
    assert stored is not None
    assert stored["_source"]["incarnation"] == recreated["entity"]["incarnation"]
    assert stored["_source"]["title"] == "Current incarnation"


@pytest.mark.parametrize(
    ("corruption", "expected_code"),
    [
        ("tenant", "GENERATION_MAPPING_MISMATCH"),
        ("generation", "GENERATION_MAPPING_MISMATCH"),
        ("compilation", "GENERATION_MAPPING_MISMATCH"),
        ("compiled_digest", "GENERATION_MAPPING_MISMATCH"),
        ("contract_digest", "GENERATION_MAPPING_MISMATCH"),
        ("mapping", "GENERATION_MAPPING_MISMATCH"),
        ("analyzer", "GENERATION_SETTINGS_MISMATCH"),
        ("settings", "GENERATION_SETTINGS_MISMATCH"),
        ("alias", "GENERATION_ALIAS_EXPOSURE"),
    ],
)
def test_physical_index_identity_and_structure_fail_closed(indexing, corruption, expected_code):
    target, _, source = retained_target(indexing)
    response, rollback_id = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    name = target["physical_index"]
    if corruption == "alias":
        alias = indexing["adapter"].request("PUT", f"/{name}/_alias/forbidden-rollback")
        assert alias.status_code == 200, alias.text
    else:
        body = deepcopy(expected_index_body(indexing, target["generation_id"]))
        metadata = body["mappings"]["_meta"]
        if corruption == "tenant":
            metadata["tenant_id"] = "wrong-tenant"
        elif corruption == "generation":
            metadata["generation_id"] = str(uuid4())
        elif corruption == "compilation":
            metadata["compilation_id"] = "wrong-compilation"
        elif corruption == "compiled_digest":
            metadata["compiled_semantic_digest"] = "sha256:" + "0" * 64
        elif corruption == "contract_digest":
            metadata["index_contract_digest"] = "sha256:" + "0" * 64
        elif corruption == "mapping":
            body["mappings"]["properties"]["item_id"]["index"] = False
        elif corruption == "analyzer":
            body["settings"]["analysis"]["analyzer"]["catalog_text_v1"]["filter"] = ["lowercase"]
        elif corruption == "settings":
            body["settings"]["number_of_replicas"] = 1
        delete_fixture_indexes(indexing["adapter"], [UUID(target["generation_id"])])
        create_fixture_index(indexing["adapter"], name, body)
    # Establish the deliberately corrupted physical state before leasing the
    # worker attempt; asynchronous fixture setup must not consume its lease.
    work = rollback.claim(indexing["worker"], indexing["tenants"][0], "rollback", 30)
    assert work is not None
    with pytest.raises(EngineFailure) as failure:
        rollback.process(indexing["worker"], indexing["adapter"], work)
    assert failure.value.code == expected_code
    assert failure.value.terminal
    assert rollback.retry(indexing["worker"], work, failure.value.code, terminal=True)
    assert get_rollback(indexing, rollback_id).json()["status"] == "failed"
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT generation_id FROM platform.search_generation
              WHERE tenant_id=:tenant AND state='active'"""),
            {"tenant": indexing["tenants"][0]},
        ).scalar_one() == UUID(str(source))


def test_transient_retry_exhaustion_and_nonexpired_lease(indexing, monkeypatch):
    target, _, _ = retained_target(indexing)
    response, rollback_id = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    first = rollback.claim(indexing["worker"], indexing["tenants"][0], "first", 30)
    assert first is not None
    assert rollback.claim(indexing["worker"], indexing["tenants"][0], "second", 30) is None

    def unavailable(*args, **kwargs):
        raise EngineFailure("ENGINE_UNAVAILABLE")

    monkeypatch.setattr(indexing["adapter"], "verify_compiled", unavailable)
    with pytest.raises(EngineFailure, match="ENGINE_UNAVAILABLE"):
        rollback.process(indexing["worker"], indexing["adapter"], first)
    assert rollback.retry(indexing["worker"], first, "ENGINE_UNAVAILABLE")
    assert get_rollback(indexing, rollback_id).json()["status"] == "retry_wait"
    make_due(indexing)
    exhausted = rollback.claim(indexing["worker"], indexing["tenants"][0], "last", 30)
    assert exhausted is not None
    exhausted["attempts"] = rollback.MAX_ATTEMPTS
    assert rollback.retry(indexing["worker"], exhausted, "ENGINE_UNAVAILABLE")
    result = get_rollback(indexing, rollback_id).json()
    assert result["status"] == "failed"
    assert result["last_error_code"] == "ROLLBACK_RETRY_EXHAUSTED"


def test_competing_rollbacks_are_fenced_to_one_serving_transition(indexing):
    target, _, source = retained_target(indexing)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(lambda _: request_rollback(indexing, target["generation_id"]), range(2))
        )
    assert [response.status_code for response, _ in responses] == [202, 202]
    first_response, _ = responses[0]
    second_response, _ = responses[1]
    assert first_response.json()["source_generation_id"] == str(source)
    assert second_response.json()["source_generation_id"] == str(source)
    with indexing["admin"].begin() as connection:
        identifiers = list(
            connection.execute(
                text("""SELECT rollback_id FROM platform.generation_rollback
                  WHERE tenant_id=:tenant ORDER BY requested_at,rollback_id"""),
                {"tenant": indexing["tenants"][0]},
            ).scalars()
        )
        first_id, second_id = identifiers
        connection.execute(
            text("""UPDATE platform.generation_rollback
              SET next_attempt_at=clock_timestamp()+interval '1 hour'
              WHERE tenant_id=:tenant AND rollback_id=:rollback"""),
            {"tenant": indexing["tenants"][0], "rollback": second_id},
        )
    assert finish_rollback(indexing, first_id)["status"] == "rolled_back"
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_rollback SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant AND rollback_id=:rollback"""),
            {"tenant": indexing["tenants"][0], "rollback": second_id},
        )
    stale = rollback.claim(indexing["worker"], indexing["tenants"][0], "stale", 30)
    assert stale is not None
    assert stale["rollback_id"] == second_id
    assert rollback.process(indexing["worker"], indexing["adapter"], stale) == "invalidated"
    assert get_rollback(indexing, second_id).json()["last_error_code"] == (
        "ROLLBACK_SERVING_FENCE_STALE"
    )
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.search_generation
              WHERE tenant_id=:tenant AND state='active'"""),
                {"tenant": indexing["tenants"][0]},
            ).scalar_one()
            == 1
        )


def test_missing_index_is_terminal_and_lease_takeover_is_fenced(indexing):
    target, _, _ = retained_target(indexing)
    response, rollback_id = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    stale = rollback.claim(indexing["worker"], indexing["tenants"][0], "stale", 1)
    assert stale is not None
    assert rollback.renew(indexing["worker"], stale, 30)
    assert rollback.claim(indexing["worker"], indexing["tenants"][0], "other", 30) is None
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_rollback
              SET lease_until=clock_timestamp()-interval '1 second'
              WHERE tenant_id=:tenant AND rollback_id=:rollback"""),
            {"tenant": indexing["tenants"][0], "rollback": rollback_id},
        )
    current = rollback.claim(indexing["worker"], indexing["tenants"][0], "current", 30)
    assert current is not None
    with pytest.raises(LeaseLost):
        rollback.process(indexing["worker"], indexing["adapter"], stale)

    delete_fixture_indexes(indexing["adapter"], [UUID(target["generation_id"])])
    with pytest.raises(EngineFailure) as failure:
        rollback.process(indexing["worker"], indexing["adapter"], current)
    assert failure.value.code == "GENERATION_INDEX_MISSING"
    assert failure.value.terminal
    assert rollback.retry(indexing["worker"], current, failure.value.code, terminal=True)
    result = get_rollback(indexing, rollback_id).json()
    assert result["status"] == "failed"
    assert result["last_error_code"] == "GENERATION_INDEX_MISSING"


def test_rls_privileges_and_downgrade_preserve_rollback_evidence(indexing):
    target, _, _ = retained_target(indexing)
    response, _ = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT relrowsecurity AND relforcerowsecurity FROM pg_class
              WHERE oid='platform.generation_rollback'::regclass""")
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege(
              'search_app','platform.generation_rollback','UPDATE')""")
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege(
              'search_worker','platform.generation_rollback','INSERT')""")
        ).scalar_one()

    with pytest.raises(DBAPIError, match="Rollback identity, provenance, and applicability"):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.generation_rollback
                  SET expected_serving_fence=:digest WHERE tenant_id=:tenant"""),
                {"tenant": indexing["tenants"][0], "digest": "sha256:" + "0" * 64},
            )

    work = rollback.claim(indexing["worker"], indexing["tenants"][0], "terminal", 30)
    assert work is not None
    assert rollback.retry(indexing["worker"], work, "TEST_TERMINAL", terminal=True)
    with pytest.raises(DBAPIError, match="Terminal rollback evidence is immutable"):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.generation_rollback SET last_error_code='tampered'
                  WHERE tenant_id=:tenant"""),
                {"tenant": indexing["tenants"][0]},
            )

    spec = importlib.util.spec_from_file_location(
        "rollback_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0036_durable_generation_rollback.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain immutable generation rollback"):
                    migration.downgrade()
        finally:
            transaction.rollback()
