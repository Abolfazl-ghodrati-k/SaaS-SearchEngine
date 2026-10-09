import importlib.util
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_generation_activation import _activate, _validated
from test_generation_rollback import (
    finish_rollback,
    request_rollback,
    retained_target,
)
from test_indexing import generation
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_plan_generation_activation import request_activation
from test_projection import projection as projection

from search_platform.indexing import retirement, rollback
from search_platform.indexing.activation import activate as activate_generation
from search_platform.indexing.generations import retire
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import lock_tenant
from search_platform.indexing.store import process as process_index
from search_platform.projection.store import worker_transaction
from search_platform.search.service import resolve_active_generation
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def claims(fixture, index=0):
    return verify_bearer("Bearer " + fixture["tokens"][index], fixture["settings"])


def url(target):
    return f"/v1/generations/{target}/retirement"


def request_retirement(fixture, target, retirement_id=None, *, index=0, body=None):
    identifier = retirement_id or uuid4()
    response = fixture["client"].post(
        url(target),
        json={} if body is None else body,
        headers={**headers(fixture, index), "Idempotency-Key": str(identifier)},
    )
    return response, identifier


def states(fixture):
    with fixture["admin"].connect() as connection:
        return dict(
            connection.execute(
                text(
                    "SELECT generation_id,state FROM platform.search_generation WHERE tenant_id=:t"
                ),
                {"t": fixture["tenants"][0]},
            ).all()
        )


def history(fixture):
    # All Task 6–13 evidence must survive byte-for-byte, including a completed rollback.
    tables = (
        "generation_plan",
        "lexical_registry_compilation",
        "serving_baseline",
        "generation_index_construction",
        "generation_rebuild",
        "generation_rebuild_item",
        "generation_catchup",
        "generation_validation",
        "generation_activation",
        "plan_generation_activation",
        "generation_rollback",
    )
    with fixture["admin"].connect() as connection:
        return {
            table: connection.execute(
                text(
                    f"SELECT to_jsonb(t) FROM platform.{table} t WHERE tenant_id=:t ORDER BY to_jsonb(t)::text"
                ),
                {"t": fixture["tenants"][0]},
            )
            .scalars()
            .all()
            for table in tables
        }


def test_retirement_preserves_provenance_physical_index_and_current_serving(indexing):
    target, _, source = retained_target(indexing)
    before = history(indexing)
    current = resolve_active_generation(indexing["runtime"], claims(indexing))
    search_before = indexing["client"].get(
        "/v1/search", params={"q": "canonical"}, headers=headers(indexing)
    )
    assert search_before.status_code == 200
    physical_before = indexing["adapter"].request("GET", f"/{target['physical_index']}").json()
    response, identifier = request_retirement(indexing, target["generation_id"])
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == "retired"
    assert result["generation_plan_id"] == target["generation_plan_id"]
    assert result["retirement_id"] == str(identifier)
    assert result["result_generation_version"] == result["generation_version"] + 1
    assert result["result_generation_epoch"] == result["generation_epoch"] + 1
    assert states(indexing)[UUID(target["generation_id"])] == "retired"
    assert states(indexing)[source] == "active"
    assert list(states(indexing).values()).count("active") == 1
    assert resolve_active_generation(indexing["runtime"], claims(indexing)) == current
    search_after = indexing["client"].get(
        "/v1/search", params={"q": "canonical"}, headers=headers(indexing)
    )
    assert search_after.status_code == 200
    assert search_after.json() == search_before.json()
    assert history(indexing) == before
    assert (
        indexing["adapter"].request("GET", f"/{target['physical_index']}").json() == physical_before
    )
    observed = indexing["client"].get(url(target["generation_id"]), headers=headers(indexing))
    assert observed.status_code == 200 and observed.json() == result
    with indexing["admin"].connect() as connection:
        record = (
            connection.execute(
                text("SELECT * FROM platform.generation_retirement WHERE tenant_id=:t"),
                {"t": indexing["tenants"][0]},
            )
            .mappings()
            .one()
        )
        assert record["generation_snapshot"]["state"] == "retained"
        assert (
            record["generation_snapshot"]["compiled_semantic_digest"]
            == target["compiled_semantic_digest"]
        )
        assert record["source_snapshot"]["generation_id"] == str(source)
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.generation_transition
              WHERE tenant_id=:t AND generation_id=:g AND state='retired'"""),
                {"t": indexing["tenants"][0], "g": target["generation_id"]},
            ).scalar_one()
            == 1
        )


@pytest.mark.parametrize(
    "activated_at", ["2026-09-30T10:00:00+00:00", "2026-09-30T10:00:00.123400+00:00"]
)
def test_database_serving_digest_matches_python_timestamp_precision(indexing, activated_at):
    target, _, source = retained_target(indexing)
    with indexing["admin"].begin() as connection:
        lock_tenant(connection, indexing["tenants"][0])
        connection.execute(
            text("""UPDATE platform.search_generation SET activated_at=CAST(:at AS timestamptz)
              WHERE tenant_id=:tenant AND generation_id=:generation AND state='active'"""),
            {"at": activated_at, "tenant": indexing["tenants"][0], "generation": source},
        )
    result, _ = request_retirement(indexing, target["generation_id"])
    assert result.status_code == 201, result.text
    assert states(indexing)[source] == "active"
    assert states(indexing)[UUID(target["generation_id"])] == "retired"


def test_exact_replay_conflicts_and_concurrent_duplicates(indexing):
    target, _, source = retained_target(indexing)
    identifier = uuid4()
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(
            pool.map(
                lambda _: request_retirement(indexing, target["generation_id"], identifier)[0],
                range(4),
            )
        )
    assert sorted(response.status_code for response in responses) == [200, 200, 200, 201]
    results = [response.json() for response in responses]
    assert len({result["retired_at"] for result in results}) == 1
    assert len({result["retirement_id"] for result in results}) == 1
    assert sum(not result["duplicate"] for result in results) == 1
    retry, _ = request_retirement(indexing, target["generation_id"], identifier)
    assert retry.status_code == 200 and retry.json()["duplicate"] is True
    for generation_id, retirement_id in ((source, identifier), (target["generation_id"], uuid4())):
        response, _ = request_retirement(indexing, generation_id, retirement_id)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_competing_distinct_retirement_intents_have_one_winner(indexing):
    target, _, _ = retained_target(indexing)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(
            pool.map(lambda _: request_retirement(indexing, target["generation_id"])[0], range(4))
        )
    assert sorted(response.status_code for response in responses) == [201, 409, 409, 409]


def test_active_generation_protection_in_api_operator_and_database(indexing):
    _, _, source = retained_target(indexing)
    response, _ = request_retirement(indexing, source)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "GENERATION_ALREADY_ACTIVE"
    from search_platform.contracts.errors import AcceptanceError

    with pytest.raises(AcceptanceError):
        retire(indexing["admin"], indexing["tenants"][0], source)
    with pytest.raises(DBAPIError, match="Active generation cannot be retired"):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.search_generation SET state='retired',
                  version=version+1,epoch=epoch+1,retired_at=clock_timestamp()
                  WHERE tenant_id=:t AND generation_id=:g"""),
                {"t": indexing["tenants"][0], "g": source},
            )
    assert states(indexing)[source] == "active"


def test_retired_target_rejects_rollback_both_activation_paths_and_direct_sql(indexing):
    target, _, _ = retained_target(indexing)
    assert request_retirement(indexing, target["generation_id"])[0].status_code == 201
    response, _ = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "GENERATION_NOT_RETAINED"
    # Task 12 preserves an exact retry as historical activation evidence. Reading
    # that result cannot re-run the transition or change terminal eligibility.
    plan_activation = request_activation(indexing)
    assert plan_activation.status_code == 200
    assert plan_activation.json()["duplicate"] is True
    assert states(indexing)[UUID(target["generation_id"])] == "retired"
    legacy = _activate(indexing, target["generation_id"])
    assert legacy.status_code == 409
    assert legacy.json()["error"]["code"] == "GENERATION_RETIRED"
    with pytest.raises(DBAPIError, match="Retired generation is terminal"):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.search_generation SET state='building',version=version+1
                  WHERE tenant_id=:t AND generation_id=:g"""),
                {"t": indexing["tenants"][0], "g": target["generation_id"]},
            )


def test_completed_rollback_history_survives_retirement_of_its_replaced_source(indexing):
    target, _, source = retained_target(indexing)
    response, identifier = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    assert finish_rollback(indexing, identifier)["status"] == "rolled_back"
    before = history(indexing)
    result, _ = request_retirement(indexing, source)
    assert result.status_code == 201, result.text
    assert result.json()["generation_plan_id"] is None
    assert history(indexing) == before
    assert states(indexing)[UUID(target["generation_id"])] == "active"


def test_already_retired_legacy_without_public_evidence_is_not_fabricated(indexing):
    target, _, _ = retained_target(indexing)
    retire(indexing["admin"], indexing["tenants"][0], UUID(target["generation_id"]))
    response, _ = request_retirement(indexing, target["generation_id"])
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "GENERATION_ALREADY_RETIRED"
    assert (
        indexing["client"].get(url(target["generation_id"]), headers=headers(indexing)).status_code
        == 404
    )


@pytest.mark.parametrize(
    "body", [{"tenant_id": "trusted"}, {"state": "retired"}, {"physical_index": "index"}, [], None]
)
def test_closed_body_rejects_unknown_fields_and_malformed_shapes(indexing, body):
    target = generation(indexing)
    response = indexing["client"].post(
        url(target),
        json=body,
        headers={**headers(indexing), "Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 400
    schema = indexing["client"].get("/openapi.json").json()
    assert (
        schema["components"]["schemas"]["GenerationRetirementRequest"]["additionalProperties"]
        is False
    )


def test_missing_invalid_identity_building_and_cross_tenant_are_rejected(indexing):
    target, _, _ = retained_target(indexing)
    building = generation(indexing)
    response, _ = request_retirement(indexing, building)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "GENERATION_NOT_RETAINED"
    assert request_retirement(indexing, uuid4())[0].status_code == 404
    assert request_retirement(indexing, target["generation_id"], index=1)[0].status_code == 404
    for key in (None, "not-a-uuid"):
        supplied = headers(indexing)
        if key is not None:
            supplied["Idempotency-Key"] = key
        assert (
            indexing["client"]
            .post(url(target["generation_id"]), json={}, headers=supplied)
            .status_code
            == 400
        )
    unauthorized = indexing["client"].post(
        url(target["generation_id"]),
        json={},
        headers={"Authorization": "Bearer " + indexing["other"], "Idempotency-Key": str(uuid4())},
    )
    assert unauthorized.status_code == 403
    assert request_retirement(indexing, target["generation_id"])[0].status_code == 201
    assert (
        indexing["client"]
        .get(url(target["generation_id"]), headers=headers(indexing, 1))
        .status_code
        == 404
    )
    with worker_transaction(indexing["worker"], indexing["tenants"][1]) as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.generation_retirement")
            ).scalar_one()
            == 0
        )
    with authenticated_transaction(indexing["runtime"], claims(indexing, 1)) as (connection, _):
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.generation_retirement")
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize("stage", ["before_commit", "after_effects", "after_commit"])
def test_process_crash_recovery_is_one_atomic_retirement(indexing, stage):
    target, _, source = retained_target(indexing)
    identifier = uuid4()
    process = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("generation_retirement_restart_probe.py"))],
        env={
            **os.environ,
            "RETIREMENT_TOKEN": indexing["tokens"][0],
            "RETIREMENT_GENERATION": target["generation_id"],
            "RETIREMENT_ID": str(identifier),
            "RETIREMENT_CRASH_STAGE": stage,
        },
        timeout=20,
        capture_output=True,
        text=True,
    )
    assert process.returncode == 23, process.stderr
    expected = "retired" if stage == "after_commit" else "retained"
    assert states(indexing)[UUID(target["generation_id"])] == expected
    assert states(indexing)[source] == "active"
    result, _ = request_retirement(indexing, target["generation_id"], identifier)
    assert result.status_code == (200 if stage == "after_commit" else 201), result.text
    assert list(states(indexing).values()).count("active") == 1


@pytest.mark.parametrize("winner", ["retirement", "rollback"])
def test_retirement_vs_rollback_commit_is_serialized(indexing, winner, monkeypatch):
    target, _, source = retained_target(indexing)
    response, identifier = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    reached, release = Event(), Event()
    if winner == "retirement":

        def pause(stage):
            if stage == "before_commit":
                reached.set()
                assert release.wait(10)

        with ThreadPoolExecutor(max_workers=2) as pool:
            retiring = pool.submit(
                retirement.request,
                indexing["runtime"],
                claims(indexing),
                UUID(target["generation_id"]),
                uuid4(),
                "race",
                checkpoint=pause,
            )
            try:
                assert reached.wait(10)
                rolling = pool.submit(finish_rollback, indexing, identifier)
            finally:
                release.set()
            assert retiring.result(timeout=15).status == "retired"
            assert rolling.result(timeout=20)["status"] == "invalidated"
        assert states(indexing)[source] == "active"
    else:
        original = rollback._commit

        def pause_rollback(connection, work, job):
            reached.set()
            assert release.wait(10)
            return original(connection, work, job)

        monkeypatch.setattr(rollback, "_commit", pause_rollback)
        with ThreadPoolExecutor(max_workers=2) as pool:
            rolling = pool.submit(finish_rollback, indexing, identifier)
            try:
                assert reached.wait(10)
                retiring = pool.submit(request_retirement, indexing, target["generation_id"])
            finally:
                release.set()
            assert rolling.result(timeout=20)["status"] == "rolled_back"
            response, _ = retiring.result(timeout=15)
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "GENERATION_ALREADY_ACTIVE"
    assert list(states(indexing).values()).count("active") == 1


@pytest.mark.parametrize("winner", ["retirement", "activation"])
def test_retirement_serializes_with_real_serving_activation(indexing, winner):
    target, _, _ = retained_target(indexing)
    # Complete source fixture construction deliveries before the existing helper
    # expects to claim its candidate's sole outstanding delivery.
    while work := claim_index(indexing["worker"], indexing["tenants"][0], "source-setup"):
        assert process_index(indexing["worker"], indexing["adapter"], work)
    candidate, _ = _validated(indexing)
    reached, release = Event(), Event()

    def pause(stage):
        if stage == "before_commit":
            reached.set()
            assert release.wait(10)

    if winner == "activation":

        def pause_activation(stage):
            if stage == "after_scope_lock":
                reached.set()
                assert release.wait(10)

        with ThreadPoolExecutor(max_workers=2) as pool:
            activating = pool.submit(
                activate_generation,
                indexing["runtime"],
                claims(indexing),
                candidate,
                uuid4(),
                checkpoint=pause_activation,
            )
            try:
                assert reached.wait(10)
                retiring = pool.submit(request_retirement, indexing, target["generation_id"])
            finally:
                release.set()
            assert activating.result(timeout=15).status == "activated"
            result, _ = retiring.result(timeout=15)
            assert result.status_code == 201
            assert result.json()["source_generation_id"] == str(candidate)
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            retiring = pool.submit(
                retirement.request,
                indexing["runtime"],
                claims(indexing),
                UUID(target["generation_id"]),
                uuid4(),
                "race",
                checkpoint=pause,
            )
            try:
                assert reached.wait(10)
                activating = pool.submit(_activate, indexing, candidate)
            finally:
                release.set()
            assert retiring.result(timeout=15).status == "retired"
            assert activating.result(timeout=15).status_code == 200
    assert states(indexing)[candidate] == "active"
    assert states(indexing)[UUID(target["generation_id"])] == "retired"
    assert list(states(indexing).values()).count("active") == 1


def commit_params(fixture, target):
    with authenticated_transaction(fixture["runtime"], claims(fixture)) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        boundary = (
            connection.execute(
                text("SELECT * FROM platform.capture_generation_rebuild_boundary(:t,:s)"),
                {"t": context.tenant_id, "s": context.source_id},
            )
            .mappings()
            .all()
        )
        generation = (
            connection.execute(
                text(
                    "SELECT * FROM platform.search_generation WHERE tenant_id=:t AND generation_id=:g"
                ),
                {"t": context.tenant_id, "g": target},
            )
            .mappings()
            .one()
        )
        serving = connection.execute(
            text(
                "SELECT to_jsonb(g) FROM platform.search_generation g WHERE tenant_id=:t AND state='active'"
            ),
            {"t": context.tenant_id},
        ).scalar_one()
        from search_platform.configuration.serving_baseline import serving_fence

        fence, _ = serving_fence(connection, context.tenant_id)
        return {
            "t": context.tenant_id,
            "s": context.source_id,
            "p": claims(fixture).sub,
            "r": uuid4(),
            "g": target,
            "v": generation["version"],
            "e": generation["epoch"],
            "serving": serving,
            "boundary": [dict(row) for row in boundary],
            "f": fence,
        }


def invoke_commit(fixture, params):
    with authenticated_transaction(fixture["runtime"], claims(fixture)) as (connection, _):
        connection.execute(
            text("""SELECT platform.commit_generation_retirement(:t,:s,:p,'test',:r,:g,:v,:e,
              CAST(:serving AS jsonb),CAST(:boundary AS jsonb),:f)"""),
            {
                **params,
                "serving": json.dumps(params["serving"]),
                "boundary": json.dumps(params["boundary"]),
            },
        )


@pytest.mark.parametrize(
    "change",
    [
        "target_version",
        "target_epoch",
        "source_version",
        "serving_fence",
        "authority_generation",
        "scope_epoch",
        "placement_epoch",
    ],
)
def test_commit_rejects_stale_serving_and_authority_snapshots(indexing, change):
    target, _, source = retained_target(indexing)
    params = commit_params(indexing, target["generation_id"])
    if change == "target_version":
        params["v"] += 1
    elif change == "target_epoch":
        params["e"] += 1
    elif change == "source_version":
        params["serving"]["version"] += 1
    elif change == "serving_fence":
        params["f"] = "sha256:" + "0" * 64
    else:
        params["boundary"][0][change] += 1
    with pytest.raises(DBAPIError, match="RETIREMENT_.*STALE"):
        invoke_commit(indexing, params)
    assert states(indexing)[source] == "active"
    assert states(indexing)[UUID(target["generation_id"])] == "retained"


def test_serving_aba_cannot_reuse_a_previous_retirement_snapshot(indexing):
    target, _, source = retained_target(indexing)
    params = commit_params(indexing, target["generation_id"])
    response, identifier = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202
    assert finish_rollback(indexing, identifier)["status"] == "rolled_back"
    with indexing["admin"].begin() as connection:
        lock_tenant(connection, indexing["tenants"][0])
        connection.execute(
            text("""UPDATE platform.search_generation SET state='retained',version=version+1,
              retained_at=clock_timestamp() WHERE tenant_id=:t AND generation_id=:g"""),
            {"t": indexing["tenants"][0], "g": target["generation_id"]},
        )
        connection.execute(
            text("""UPDATE platform.search_generation SET state='active',version=version+1,
              activated_at=clock_timestamp() WHERE tenant_id=:t AND generation_id=:g"""),
            {"t": indexing["tenants"][0], "g": source},
        )
    with pytest.raises(DBAPIError, match="RETIREMENT_SERVING_FENCE_STALE"):
        invoke_commit(indexing, params)
    assert request_retirement(indexing, target["generation_id"])[0].status_code == 201


def test_rls_privileges_terminal_evidence_and_migration_guard(indexing):
    target, _, _ = retained_target(indexing)
    assert request_retirement(indexing, target["generation_id"])[0].status_code == 201
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT relrowsecurity AND relforcerowsecurity
          FROM pg_class WHERE oid='platform.generation_retirement'::regclass""")
        ).scalar_one()
        for role in ("search_app", "search_worker"):
            for operation in ("INSERT", "UPDATE", "DELETE"):
                assert not connection.execute(
                    text("""SELECT has_table_privilege(
                  :role,'platform.generation_retirement',:operation)"""),
                    {"role": role, "operation": operation},
                ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_function_privilege('search_worker',
          'platform.commit_generation_retirement(text,text,text,text,uuid,uuid,bigint,bigint,jsonb,jsonb,text)',
          'EXECUTE')""")
        ).scalar_one()
    with pytest.raises(DBAPIError, match="Terminal retirement evidence is immutable"):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.generation_retirement SET requested_request_id='tampered' WHERE tenant_id=:t"
                ),
                {"t": indexing["tenants"][0]},
            )
    spec = importlib.util.spec_from_file_location(
        "retirement_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0037_durable_generation_retirement.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain immutable generation retirement"):
                    migration.downgrade()
        finally:
            transaction.rollback()
