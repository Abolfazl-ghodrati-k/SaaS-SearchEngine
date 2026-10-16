"""Managed abandonment uses Task 15's exact physical deletion protections."""

import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_compiled_index_construction import setup_generation
from test_generation_cleanup import expire, owned_body, request_cleanup, row, take
from test_generation_retirement import claims, states
from test_generation_rollback import retained_target
from test_indexing import create_fixture_index, delete_fixture_indexes
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_plan_generation_activation import pass_validation, request_activation, take_activation
from test_plan_generation_catchup import (
    complete_plan_rebuild,
    finish_catchup,
    request_catchup,
    take_catchup,
)
from test_plan_generation_rebuild import complete_compiled_index
from test_projection import projection as projection

from search_platform.indexing import catchup, cleanup, plan_activation
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.tenancy.authentication import authenticated_transaction


def abandon(fixture, generation, identifier=None, reason="operator_stopped", index=0):
    identifier = identifier or str(uuid4())
    return fixture["client"].post(
        f"/v1/generations/{generation}/abandonment",
        json={"abandonment_id": identifier, "reason": reason},
        headers={**headers(fixture, index), "Idempotency-Key": identifier},
    )


@pytest.mark.parametrize(
    "phase", ["constructed", "prepared", "rebuilt", "caught_up", "failed_recovery"]
)
def test_never_served_abandonment_and_managed_cleanup(indexing, phase):
    if phase == "constructed":
        target = setup_generation(indexing)
    elif phase == "prepared":
        target = complete_compiled_index(indexing)
    else:
        target = complete_plan_rebuild(indexing)
        if phase in ("caught_up", "failed_recovery"):
            assert request_catchup(indexing).status_code == 202
            if phase == "caught_up":
                assert finish_catchup(indexing) == "caught_up"
            else:
                work = take_catchup(indexing)
                assert catchup.retry(indexing["worker"], work, "TEST_FAILURE", terminal=True)
    generation = target["generation_id"]
    identifier = str(uuid4())
    response = abandon(indexing, generation, identifier)
    assert response.status_code == 201, response.text
    assert states(indexing)[UUID(generation)] == "abandoned"
    assert abandon(indexing, generation, identifier).status_code == 200
    assert abandon(indexing, generation, identifier, reason="intent_superseded").status_code == 409
    assert abandon(indexing, generation).status_code == 409
    if phase != "constructed":
        assert request_cleanup(indexing, generation)[0].status_code == 202
        assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
        result = row(indexing)
        assert result["status"] == "cleaned" and result["retirement_id"] is None
        assert str(result["abandonment_id"]) == identifier
        assert result["index_uuid"]
    assert indexing["adapter"].request("GET", f"/{target['physical_index']}").status_code == 404
    assert (
        indexing["client"]
        .get(f"/v1/generations/{generation}/abandonment", headers=headers(indexing))
        .json()["abandonment_id"]
        == identifier
    )
    with pytest.raises(DBAPIError):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.search_generation SET state='building',version=version+1 WHERE tenant_id=:tenant AND generation_id=:generation"
                ),
                {"tenant": indexing["tenants"][0], "generation": generation},
            )


def test_abandonment_fences_authoritative_workers_and_pending_activation(indexing):
    target = complete_plan_rebuild(indexing)
    assert request_catchup(indexing).status_code == 202
    work = take_catchup(indexing)
    rejected = abandon(indexing, target["generation_id"])
    assert (
        rejected.status_code == 409
        and rejected.json()["error"]["code"] == "ABANDONMENT_WORKERS_AUTHORITATIVE"
    )
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.generation_catchup SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": indexing["tenants"][0]},
        )
    assert abandon(indexing, target["generation_id"]).status_code == 201
    with pytest.raises(LeaseLost):
        catchup.process(indexing["worker"], work, adapter=indexing["adapter"])
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))


def test_abandonment_rejects_activating_active_and_rollback_relevant(indexing):
    target, _ = pass_validation(indexing)
    assert request_activation(indexing).status_code == 202
    assert abandon(indexing, target["generation_id"]).status_code == 409
    assert (
        plan_activation.process(indexing["worker"], indexing["adapter"], take_activation(indexing))
        == "active"
    )
    assert abandon(indexing, target["generation_id"]).status_code == 409
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 409


def test_retained_generation_uses_retirement_and_cannot_be_abandoned(indexing):
    target, _, _ = retained_target(indexing)
    assert abandon(indexing, target["generation_id"]).status_code == 409
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 409


def test_abandoned_cleanup_rejects_replacement_index_and_keeps_evidence(indexing):
    target = complete_compiled_index(indexing)
    body = owned_body(indexing, target)
    assert abandon(indexing, target["generation_id"]).status_code == 201
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    work = take(indexing)

    # Persist the original UUID but stop before deleting it.
    def stop(stage):
        if stage == "before_delete":
            raise LeaseLost()

    assert not cleanup.process(indexing["worker"], indexing["adapter"], work, checkpoint=stop)
    assert row(indexing)["index_uuid"]
    delete_fixture_indexes(indexing["adapter"], [UUID(target["generation_id"])])
    create_fixture_index(indexing["adapter"], target["physical_index"], body)
    expire(indexing)
    assert not cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    assert row(indexing)["status"] == "failed"
    assert indexing["adapter"].request("GET", f"/{target['physical_index']}").status_code == 200


def test_cross_tenant_abandonment_cleanup_and_rls(indexing):
    target = complete_compiled_index(indexing)
    generation = target["generation_id"]
    assert abandon(indexing, generation, index=1).status_code == 404
    assert request_cleanup(indexing, generation, index=1)[0].status_code == 404
    assert abandon(indexing, generation).status_code == 201
    assert (
        indexing["client"]
        .get(f"/v1/generations/{generation}/abandonment", headers=headers(indexing, 1))
        .status_code
        == 404
    )
    assert request_cleanup(indexing, generation)[0].status_code == 202
    assert (
        indexing["client"]
        .get(f"/v1/generations/{generation}/cleanup", headers=headers(indexing, 1))
        .status_code
        == 404
    )
    for engine, transaction in (
        (indexing["runtime"], authenticated_transaction),
        (indexing["worker"], worker_transaction),
    ):
        argument = claims(indexing, 1) if engine is indexing["runtime"] else indexing["tenants"][1]
        with transaction(engine, argument) as result:
            connection = result[0] if isinstance(result, tuple) else result
            for table in ("generation_abandonment", "generation_cleanup"):
                assert (
                    connection.execute(
                        text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"),
                        {"tenant": indexing["tenants"][0]},
                    ).scalar_one()
                    == 0
                )


@pytest.mark.parametrize(
    "stage",
    [
        "before_persistence",
        "after_persistence",
        "before_delete",
        "during_delete",
        "after_delete",
        "before_completion_commit",
        "after_completion",
    ],
)
def test_real_abandoned_cleanup_crashes_reconcile(indexing, stage):
    target = complete_compiled_index(indexing)
    assert abandon(indexing, target["generation_id"]).status_code == 201
    identifier = str(uuid4())
    requesting = stage in ("before_persistence", "after_persistence")
    if not requesting:
        assert (
            request_cleanup(indexing, target["generation_id"], UUID(identifier))[0].status_code
            == 202
        )
    process = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("generation_cleanup_restart_probe.py"))],
        env={
            **os.environ,
            "CLEANUP_MODE": "request" if requesting else "worker",
            "CLEANUP_TOKEN": indexing["tokens"][0],
            "CLEANUP_TENANT": indexing["tenants"][0],
            "CLEANUP_GENERATION": target["generation_id"],
            "CLEANUP_ID": identifier,
            "CLEANUP_CRASH_STAGE": stage,
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert process.returncode == 23, process.stderr
    if requesting:
        assert request_cleanup(indexing, target["generation_id"], UUID(identifier))[
            0
        ].status_code == (202 if stage == "before_persistence" else 200)
    if stage != "after_completion":
        expire(indexing)
        assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    assert row(indexing)["status"] == "cleaned"
    assert states(indexing)[UUID(target["generation_id"])] == "abandoned"


@pytest.mark.parametrize("stage", ["before_commit", "after_commit"])
def test_real_abandonment_crash_is_atomic_and_replayable(indexing, stage):
    from test_generation_recovery import crash

    target = complete_compiled_index(indexing)
    identifier = str(uuid4())
    crash(indexing, "abandon", stage, identifier=identifier, generation=target["generation_id"])
    response = abandon(indexing, target["generation_id"], identifier)
    assert response.status_code == (201 if stage == "before_commit" else 200), response.text
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))


@pytest.mark.parametrize("created", [False, True])
def test_abandoned_construction_intent_reclaims_absence_or_lost_creation_ack(indexing, created):
    from test_compiled_index_construction import request_index
    from test_generation_recovery import crash

    target = setup_generation(indexing)
    assert request_index(indexing).status_code == 202
    if created:
        crash(indexing, "construction_worker", "after_create")
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.generation_index_construction SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
                ),
                {"tenant": indexing["tenants"][0]},
            )
    assert abandon(indexing, target["generation_id"]).status_code == 201
    assert request_cleanup(indexing, target["generation_id"])[0].status_code == 202
    assert cleanup.process(indexing["worker"], indexing["adapter"], take(indexing))
    assert row(indexing)["deletion_observation"] == ("deleted" if created else "already_absent")
