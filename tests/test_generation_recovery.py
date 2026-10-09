"""Real PostgreSQL/OpenSearch qualification of immutable recovery lineages."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_generation_retirement import claims
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_mutation_lifecycle import mutation
from test_plan_generation_activation import pass_validation, request_activation, take_activation
from test_plan_generation_catchup import (
    CATCHUP,
    finish_catchup,
    get_catchup,
    mutate_and_project,
    take_catchup,
)
from test_plan_generation_validation import (
    finish_validation,
    get_validation,
    take_validation,
)
from test_projection import projection as projection

from search_platform.indexing import catchup, plan_activation, validation
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.tenancy.authentication import authenticated_transaction

BASE = CATCHUP.removesuffix("/catch-up")


def create_c(fixture, parent, identifier=None, index=0):
    identifier = identifier or str(uuid4())
    return fixture["client"].post(
        BASE + "/catch-up-attempts",
        json={"catchup_id": identifier, "supersedes_id": parent},
        headers={**headers(fixture, index), "Idempotency-Key": identifier},
    )


def create_d(fixture, catchup_id, parent, identifier=None, index=0):
    identifier = identifier or str(uuid4())
    return fixture["client"].post(
        BASE + "/validation-attempts",
        json={"validation_id": identifier, "supersedes_id": parent, "catchup_id": catchup_id},
        headers={**headers(fixture, index), "Idempotency-Key": identifier},
    )


def history(fixture, kind, identifier, index=0):
    return fixture["client"].get(
        BASE + f"/{kind}-attempts/{identifier}", headers=headers(fixture, index)
    )


def converge(fixture, generation):
    from test_plan_generation_catchup import make_catchup_due

    from search_platform.indexing.store import claim as claim_index
    from search_platform.indexing.store import process as process_index

    for _ in range(16):
        while work := claim_index(fixture["worker"], fixture["tenants"][0], "recovery-index"):
            assert process_index(fixture["worker"], fixture["adapter"], work)
        if get_catchup(fixture).json()["status"] == "caught_up":
            fixture["adapter"].refresh(generation["physical_index"])
            return
        make_catchup_due(fixture)
        result = catchup.process(
            fixture["worker"], take_catchup(fixture), adapter=fixture["adapter"]
        )
        assert result not in ("failed", "superseded")
    raise AssertionError("Recovery did not converge")


def test_stale_validation_recovers_same_generation_with_immutable_evidence(indexing):
    generation, created = pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    d1 = get_validation(indexing).json()
    mutate_and_project(
        indexing, mutation("patch", created, event="drift", title="Recovered canonical")
    )
    from search_platform.contracts.errors import AcceptanceError

    with pytest.raises(AcceptanceError) as rejected:
        plan_activation.request(
            indexing["runtime"],
            claims(indexing),
            "catalog-default",
            "activation-1",
            "plan-1",
            "drift-proof",
        )
    assert rejected.value.status == 409
    assert request_activation(indexing).status_code == 409
    c2 = create_c(indexing, c1["catchup_id"])
    assert c2.status_code == 202, c2.text
    assert c2.json()["generation_id"] == generation["generation_id"]
    assert c2.json()["attempt_number"] == 2
    assert c2.json()["starting_boundary"] == c1["starting_boundary"]
    assert c2.json()["target_digest"] != c1["target_digest"]
    assert request_activation(indexing).status_code == 409
    converge(indexing, generation)
    d2 = create_d(indexing, c2.json()["catchup_id"], d1["validation_id"])
    assert d2.status_code == 202, d2.text
    assert finish_validation(indexing)["readiness_result"] == "passed"
    assert request_activation(indexing).status_code == 202
    assert (
        plan_activation.process(indexing["worker"], indexing["adapter"], take_activation(indexing))
        == "active"
    )
    old_c = history(indexing, "catch-up", c1["catchup_id"]).json()
    old_d = history(indexing, "validation", d1["validation_id"]).json()
    assert {k: v for k, v in old_c.items() if k != "is_current"} == {
        k: v for k, v in c1.items() if k != "is_current"
    }
    assert {k: v for k, v in old_d.items() if k != "is_current"} == {
        k: v for k, v in d1.items() if k != "is_current"
    }
    with indexing["admin"].connect() as connection:
        chain = connection.execute(
            text("""SELECT a.validation_id,v.catchup_id,c.attempt_number FROM platform.plan_generation_activation a
          JOIN platform.generation_validation_attempt v ON v.tenant_id=a.tenant_id AND v.validation_id=a.validation_id
          JOIN platform.generation_catchup_attempt c ON c.tenant_id=v.tenant_id AND c.catchup_id=v.catchup_id
          WHERE a.tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        ).one()
    assert (
        str(chain[0]) == d2.json()["validation_id"]
        and str(chain[1]) == c2.json()["catchup_id"]
        and chain[2] == 2
    )


def test_mutation_during_recovery_requires_c3_and_old_d_cannot_authorize(indexing):
    generation, created = pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    d1 = get_validation(indexing).json()
    second = mutate_and_project(
        indexing, mutation("patch", created, event="drift-2", title="Second")
    )
    c2 = create_c(indexing, c1["catchup_id"])
    assert c2.status_code == 202
    mutate_and_project(indexing, mutation("patch", second, event="during-c2", title="Third"))
    converge(indexing, generation)
    d2 = create_d(indexing, c2.json()["catchup_id"], d1["validation_id"])
    assert d2.status_code == 202, d2.text
    assert finish_validation(indexing)["readiness_result"] == "needs_catchup"
    assert request_activation(indexing).status_code == 409
    c3 = create_c(indexing, c2.json()["catchup_id"])
    assert c3.status_code == 202, c3.text
    converge(indexing, generation)
    d3 = create_d(indexing, c3.json()["catchup_id"], d2.json()["validation_id"])
    assert d3.status_code == 202, d3.text
    assert finish_validation(indexing)["readiness_result"] == "passed"
    assert request_activation(indexing).status_code == 202


def test_new_pending_and_failed_validation_never_falls_back(indexing):
    _, _ = pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    d1 = get_validation(indexing).json()
    d2 = create_d(indexing, c1["catchup_id"], d1["validation_id"])
    assert d2.status_code == 202, d2.text
    assert request_activation(indexing).status_code == 409
    work = take_validation(indexing)
    assert validation.retry(indexing["worker"], work, "TEST_TERMINAL", terminal=True)
    assert request_activation(indexing).status_code == 409
    assert (
        history(indexing, "validation", d1["validation_id"]).json()["readiness_result"] == "passed"
    )
    with pytest.raises(LeaseLost):
        validation.process(indexing["worker"], indexing["adapter"], work)


def test_concurrent_creation_retry_identity_and_cross_tenant_reads(indexing):
    generation, created = pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    d1 = get_validation(indexing).json()
    mutate_and_project(
        indexing, mutation("patch", created, event="concurrent-drift", title="Concurrent")
    )
    identifier = str(uuid4())
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(
            pool.map(lambda _: create_c(indexing, c1["catchup_id"], identifier), range(4))
        )
    assert sorted(r.status_code for r in responses) == [200, 200, 200, 202]
    assert len({r.json()["target_digest"] for r in responses}) == 1
    assert create_c(indexing, None, identifier).status_code == 409
    assert create_c(indexing, c1["catchup_id"]).status_code == 409
    assert create_c(indexing, c1["catchup_id"], index=1).status_code == 404
    assert history(indexing, "catch-up", identifier, index=1).status_code == 404
    assert history(indexing, "validation", d1["validation_id"], index=1).status_code == 404
    assert create_d(indexing, identifier, d1["validation_id"], index=1).status_code == 404
    converge(indexing, generation)
    did = str(uuid4())
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(
            pool.map(lambda _: create_d(indexing, identifier, d1["validation_id"], did), range(4))
        )
    assert sorted(r.status_code for r in responses) == [200, 200, 200, 202]
    assert create_d(indexing, c1["catchup_id"], d1["validation_id"], did).status_code == 409
    for engine, transaction in (
        (indexing["runtime"], authenticated_transaction),
        (indexing["worker"], worker_transaction),
    ):
        argument = claims(indexing, 1) if engine is indexing["runtime"] else indexing["tenants"][1]
        with transaction(engine, argument) as result:
            connection = result[0] if isinstance(result, tuple) else result
            for table in ("generation_catchup_attempt", "generation_validation_attempt"):
                assert (
                    connection.execute(
                        text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"),
                        {"tenant": indexing["tenants"][0]},
                    ).scalar_one()
                    == 0
                )


@pytest.mark.parametrize("change", ["authority", "scope", "placement", "topology", "serving"])
def test_terminal_plan_drift_refuses_recovery(indexing, change):
    if change == "topology":
        from test_plan_generation_catchup import complete_plan_rebuild, request_catchup

        complete_plan_rebuild(indexing)
        assert request_catchup(indexing).status_code == 202
        assert finish_catchup(indexing) == "caught_up"
    else:
        pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    with indexing["admin"].begin() as connection:
        if change == "serving":
            # A serving history change invalidates the bootstrap plan, including ABA.
            connection.execute(
                text(
                    "UPDATE platform.search_generation SET activated_at=clock_timestamp() WHERE tenant_id=:tenant"
                ),
                {"tenant": indexing["tenants"][0]},
            )
        elif change == "placement":
            connection.execute(
                text(
                    "UPDATE platform.tenant SET placement_epoch=placement_epoch+1 WHERE tenant_id=:tenant"
                ),
                {"tenant": indexing["tenants"][0]},
            )
        elif change == "topology":
            connection.execute(
                text(
                    "UPDATE platform.ownership_scope SET scope_id='changed-scope' WHERE tenant_id=:tenant"
                ),
                {"tenant": indexing["tenants"][0]},
            )
        else:
            field = "authority_generation" if change == "authority" else "scope_epoch"
            connection.execute(
                text(
                    f"UPDATE platform.ownership_scope SET {field}={field}+1 WHERE tenant_id=:tenant"
                ),
                {"tenant": indexing["tenants"][0]},
            )
    assert create_c(indexing, c1["catchup_id"]).status_code == 409
    assert history(indexing, "catch-up", c1["catchup_id"]).json()["is_current"]


def test_recovery_stale_worker_and_lease_takeover(indexing):
    generation, created = pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    mutate_and_project(
        indexing, mutation("patch", created, event="lease-drift", title="Lease takeover")
    )
    assert create_c(indexing, c1["catchup_id"]).status_code == 202
    old = take_catchup(indexing)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.generation_catchup SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": indexing["tenants"][0]},
        )
    fresh = take_catchup(indexing)
    with pytest.raises(LeaseLost):
        catchup.process(indexing["worker"], old, adapter=indexing["adapter"])
    assert catchup.process(indexing["worker"], fresh, adapter=indexing["adapter"]) == "pending"
    converge(indexing, generation)
    with pytest.raises(DBAPIError):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.generation_catchup_attempt SET processed_count=processed_count+1 WHERE tenant_id=:tenant AND catchup_id=:identity"
                ),
                {"tenant": indexing["tenants"][0], "identity": c1["catchup_id"]},
            )


def test_closed_attempt_schemas_and_mismatching_idempotency_key(indexing):
    pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    body = {"catchup_id": str(uuid4()), "supersedes_id": c1["catchup_id"], "target": []}
    assert (
        indexing["client"]
        .post(BASE + "/catch-up-attempts", json=body, headers=headers(indexing))
        .status_code
        == 400
    )
    body.pop("target")
    assert (
        indexing["client"]
        .post(
            BASE + "/catch-up-attempts",
            json=body,
            headers={**headers(indexing), "Idempotency-Key": str(uuid4())},
        )
        .status_code
        == 400
    )
    schemas = indexing["client"].get("/openapi.json").json()["components"]["schemas"]
    for name in ("PlanGenerationCatchupAttemptRequest", "PlanGenerationValidationAttemptRequest"):
        assert schemas[name]["additionalProperties"] is False


def test_mutation_after_activation_request_recovers_with_new_activation_evidence(indexing):
    from test_plan_generation_activation import get_activation

    generation, created = pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    d1 = get_validation(indexing).json()
    a1 = request_activation(indexing)
    assert a1.status_code == 202
    # Drift immediately before the worker attempts the serving switch.
    mutate_and_project(
        indexing, mutation("patch", created, event="before-activation", title="Newest")
    )
    assert (
        plan_activation.process(indexing["worker"], indexing["adapter"], take_activation(indexing))
        == "invalidated"
    )
    c2 = create_c(indexing, c1["catchup_id"])
    assert c2.status_code == 202, c2.text
    converge(indexing, generation)
    d2 = create_d(indexing, c2.json()["catchup_id"], d1["validation_id"])
    assert d2.status_code == 202
    assert finish_validation(indexing)["readiness_result"] == "passed"
    identifier = str(uuid4())
    body = {
        "generation_activation_id": identifier,
        "supersedes_id": a1.json()["generation_activation_id"],
        "validation_id": d2.json()["validation_id"],
    }
    response = indexing["client"].post(
        BASE + "/activation-attempts",
        json=body,
        headers={**headers(indexing), "Idempotency-Key": identifier},
    )
    assert response.status_code == 202, response.text
    assert (
        plan_activation.process(indexing["worker"], indexing["adapter"], take_activation(indexing))
        == "active"
    )
    assert get_activation(indexing).json()["generation_activation_id"] == identifier
    previous = history(indexing, "activation", a1.json()["generation_activation_id"])
    assert previous.status_code == 200 and previous.json()["status"] == "invalidated"
    assert (
        indexing["client"]
        .post(BASE + "/activation-attempts", json=body, headers=headers(indexing))
        .status_code
        == 200
    )


def crash(fixture, mode, stage, identifier=None, parent=None, catchup_id=None, generation=None):
    import os
    import subprocess
    import sys
    from pathlib import Path

    process = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("generation_recovery_restart_probe.py"))],
        env={
            **os.environ,
            "RECOVERY_MODE": mode,
            "RECOVERY_STAGE": stage,
            "RECOVERY_TENANT": fixture["tenants"][0],
            "RECOVERY_TOKEN": fixture["tokens"][0],
            "RECOVERY_ID": str(identifier or uuid4()),
            "RECOVERY_PARENT": str(parent or ""),
            "RECOVERY_CATCHUP": str(catchup_id or ""),
            "RECOVERY_GENERATION": str(generation or ""),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert process.returncode == 23, process.stderr


@pytest.mark.parametrize("kind", ["catchup", "validation"])
@pytest.mark.parametrize("stage", ["before_commit", "after_commit"])
def test_real_attempt_creation_crashes_preserve_history_and_retry_identity(indexing, kind, stage):
    generation, created = pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    d1 = get_validation(indexing).json()
    identifier = str(uuid4())
    parent = c1["catchup_id"] if kind == "catchup" else d1["validation_id"]
    if kind == "catchup":
        mutate_and_project(
            indexing, mutation("patch", created, event="creation-crash", title="Crash recovery")
        )
    crash(indexing, kind + "_request", stage, identifier, parent, c1["catchup_id"])
    response = (
        create_c(indexing, parent, identifier)
        if kind == "catchup"
        else create_d(indexing, c1["catchup_id"], parent, identifier)
    )
    assert response.status_code == (202 if stage == "before_commit" else 200), response.text
    assert response.json()["attempt_number"] == 2
    if kind == "catchup":
        converge(indexing, generation)
    else:
        assert finish_validation(indexing)["readiness_result"] == "passed"


@pytest.mark.parametrize("stage", ["enqueue", "completion"])
def test_real_catchup_crash_lease_takeover_and_atomic_completion(indexing, stage):
    from test_plan_generation_catchup import make_catchup_due

    from search_platform.indexing.store import claim as claim_index
    from search_platform.indexing.store import process as process_index

    generation, created = pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    mutate_and_project(
        indexing, mutation("patch", created, event="enqueue-crash", title="Recovered enqueue")
    )
    response = create_c(indexing, c1["catchup_id"])
    assert response.status_code == 202
    if stage == "completion":
        for _ in range(8):
            state = get_catchup(indexing).json()
            if state["phase"] == "converge":
                break
            make_catchup_due(indexing)
            catchup.process(indexing["worker"], take_catchup(indexing), adapter=indexing["adapter"])
            while work := claim_index(indexing["worker"], indexing["tenants"][0], "crash-index"):
                assert process_index(indexing["worker"], indexing["adapter"], work)
        assert get_catchup(indexing).json()["phase"] == "converge"
    crash(indexing, "catchup_worker", stage)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.generation_catchup SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": indexing["tenants"][0]},
        )
    converge(indexing, generation)
    assert get_catchup(indexing).json()["attempts"] >= 2


def test_real_validation_completion_crash_keeps_result_unpublished_until_takeover(indexing):
    from test_plan_generation_validation import step_validation

    pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    d1 = get_validation(indexing).json()
    assert create_d(indexing, c1["catchup_id"], d1["validation_id"]).status_code == 202
    for _ in range(12):
        if get_validation(indexing).json()["phase"] == "finalize":
            break
        step_validation(indexing)
    assert get_validation(indexing).json()["phase"] == "finalize"
    crash(indexing, "validation_worker", "completion")
    assert get_validation(indexing).json()["readiness_result"] is None
    assert request_activation(indexing).status_code == 409
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.generation_validation SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": indexing["tenants"][0]},
        )
    assert finish_validation(indexing)["readiness_result"] == "passed"


def test_same_boundary_new_attempt_cannot_reuse_old_validation_or_worker(indexing):
    from test_plan_generation_validation import ready_generation, request_validation

    generation, _ = ready_generation(indexing)
    assert request_validation(indexing).status_code == 202
    for _ in range(12):
        old_validation = take_validation(indexing)
        if (
            validation.process(indexing["worker"], indexing["adapter"], old_validation)
            == "validated"
        ):
            break
    d1 = get_validation(indexing).json()
    c1 = get_catchup(indexing).json()
    assert d1["readiness_result"] == "passed"
    c2 = create_c(indexing, c1["catchup_id"])
    assert c2.status_code == 202
    assert c2.json()["target_digest"] == c1["target_digest"]
    for _ in range(5):
        old_catchup = take_catchup(indexing)
        if (
            catchup.process(indexing["worker"], old_catchup, adapter=indexing["adapter"])
            == "caught_up"
        ):
            break
    assert request_activation(indexing).status_code == 409
    assert create_c(indexing, c2.json()["catchup_id"]).status_code == 202
    with pytest.raises(LeaseLost):
        catchup.process(indexing["worker"], old_catchup, adapter=indexing["adapter"])
    converge(indexing, generation)
    c3 = get_catchup(indexing).json()
    assert create_d(indexing, c3["catchup_id"], d1["validation_id"]).status_code == 202
    with pytest.raises(LeaseLost):
        validation.process(indexing["worker"], indexing["adapter"], old_validation)
    assert finish_validation(indexing)["readiness_result"] == "passed"


def test_concurrent_distinct_successors_have_one_winner(indexing):
    pass_validation(indexing)
    parent = get_catchup(indexing).json()["catchup_id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: create_c(indexing, parent), range(2)))
    assert sorted(response.status_code for response in responses) == [202, 409]
    winner = next(
        response.json()["catchup_id"] for response in responses if response.status_code == 202
    )
    assert get_catchup(indexing).json()["catchup_id"] == winner


def test_recovering_candidate_preserves_existing_serving_authority(indexing):
    from test_mutation_lifecycle import canonical
    from test_plan_generation_activation import pass_legacy_replacement_validation

    from search_platform.indexing.store import claim as claim_index
    from search_platform.indexing.store import process as process_index
    from search_platform.search.service import resolve_active_generation

    previous, generation = pass_legacy_replacement_validation(indexing)
    serving = resolve_active_generation(indexing["runtime"], claims(indexing))
    assert str(serving.generation_id) == previous
    c1 = get_catchup(indexing).json()
    d1 = get_validation(indexing).json()
    item = canonical(indexing)
    accepted = {
        "entity": {"incarnation": str(item["incarnation"])},
        "result": {
            "head_revision": item["head_revision"],
            "domain_revision": item["domain_revision"],
        },
    }
    mutate_and_project(
        indexing, mutation("patch", accepted, event="serving-recovery", title="Serving recovery")
    )
    assert create_c(indexing, c1["catchup_id"]).status_code == 202
    assert resolve_active_generation(indexing["runtime"], claims(indexing)) == serving
    while work := claim_index(indexing["worker"], indexing["tenants"][0], "serving-recovery-index"):
        assert process_index(indexing["worker"], indexing["adapter"], work)
    converge(indexing, generation)
    c2 = get_catchup(indexing).json()
    assert create_d(indexing, c2["catchup_id"], d1["validation_id"]).status_code == 202
    assert finish_validation(indexing)["readiness_result"] == "passed"
    assert resolve_active_generation(indexing["runtime"], claims(indexing)) == serving
    assert request_activation(indexing).status_code == 202
    assert (
        plan_activation.process(indexing["worker"], indexing["adapter"], take_activation(indexing))
        == "active"
    )
    assert (
        str(resolve_active_generation(indexing["runtime"], claims(indexing)).generation_id)
        == generation["generation_id"]
    )


@pytest.mark.parametrize("phase", ["catchup", "validation", "activation"])
def test_revoked_controller_cannot_complete_recovery_or_activation(indexing, phase):
    pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    d1 = get_validation(indexing).json()
    if phase == "catchup":
        assert create_c(indexing, c1["catchup_id"]).status_code == 202
        work = take_catchup(indexing)
    elif phase == "validation":
        assert create_d(indexing, c1["catchup_id"], d1["validation_id"]).status_code == 202
        work = take_validation(indexing)
    else:
        assert request_activation(indexing).status_code == 202
        work = take_activation(indexing)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.source_registration SET active=false WHERE tenant_id=:tenant AND source_id='source'"
            ),
            {"tenant": indexing["tenants"][0]},
        )
    if phase == "catchup":
        assert catchup.process(indexing["worker"], work, adapter=indexing["adapter"]) == "failed"
    elif phase == "validation":
        assert validation.process(indexing["worker"], indexing["adapter"], work) == "superseded"
    else:
        assert (
            plan_activation.process(indexing["worker"], indexing["adapter"], work) == "invalidated"
        )
    assert create_c(indexing, c1["catchup_id"]).status_code == 401
    with indexing["admin"].connect() as connection:
        assert not connection.execute(
            text(
                "SELECT count(*) FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
            ),
            {"tenant": indexing["tenants"][0]},
        ).scalar_one()
