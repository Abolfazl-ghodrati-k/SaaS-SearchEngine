"""Qualify 0039 with populated 0038 evidence and evidence-preserving refusal."""

import importlib.util
import json
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup
from test_indexing import indexing
from test_plan_generation_catchup import complete_plan_rebuild
from test_projection import projection

from search_platform.indexing.catchup import _boundary_digest


def test_upgrade_populated_0038_preserves_original_catchup_and_refuses_erasure(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    name = "recovery_upgrade_" + uuid4().hex
    scratch_url = admin.url.set(database=name)
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    scratch = create_engine(scratch_url)
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        for variable in ("DATABASE_URL", "TEST_ADMIN_URL", "TEST_WORKER_URL"):
            url = create_engine(os.environ[variable]).url.set(database=name)
            monkeypatch.setenv(variable, url.render_as_string(hide_password=False))
        monkeypatch.setenv("DATABASE_URL", scratch_url.render_as_string(hide_password=False))
        command.upgrade(config, "0038")
        # Use the established real fixtures to construct the entire plan/index/rebuild
        # lineage. Only the catch-up row is inserted through the old 0033 contract.
        with ExitStack() as resources:
            local = resources.enter_context(contextmanager(setup.__wrapped__)())
            local = resources.enter_context(contextmanager(projection.__wrapped__)(local))
            local = resources.enter_context(contextmanager(indexing.__wrapped__)(local))
            generation = complete_plan_rebuild(local)
            with scratch.begin() as connection:
                r = (
                    connection.execute(
                        text("SELECT * FROM platform.generation_rebuild WHERE tenant_id=:tenant"),
                        {"tenant": local["tenants"][0]},
                    )
                    .mappings()
                    .one()
                )
                connection.execute(
                    text("""INSERT INTO platform.generation_catchup
                  (placement_bucket,tenant_id,generation_id,generation_epoch,schema_version,placement_epoch,
                   requested_by_source_id,phase,starting_boundary,target_boundary,generation_plan_id,
                   physical_index,generation_version,index_contract_digest,rebuild_baseline_digest,target_digest,
                   requested_principal_id,requested_request_id)
                  VALUES (:placement_bucket,:tenant_id,:generation_id,:generation_epoch,:schema_version,:placement_epoch,
                    :requested_by_source_id,'drain',CAST(:boundary AS jsonb),CAST(:boundary AS jsonb),:generation_plan_id,
                    :physical_index,:generation_version,:index_contract_digest,:baseline_digest,:target_digest,
                    :requested_principal_id,'pre-0039-evidence')"""),
                    {
                        **dict(r),
                        "boundary": json.dumps(r["boundary"]),
                        "target_digest": _boundary_digest(r["boundary"]),
                    },
                )
                old = dict(
                    connection.execute(
                        text(
                            "SELECT * FROM platform.generation_catchup WHERE generation_id=:generation"
                        ),
                        {"generation": generation["generation_id"]},
                    )
                    .mappings()
                    .one()
                )
            try:
                command.upgrade(config, "0039")
                with scratch.connect() as connection:
                    new = dict(
                        connection.execute(
                            text(
                                "SELECT * FROM platform.generation_catchup_attempt WHERE generation_id=:generation"
                            ),
                            {"generation": generation["generation_id"]},
                        )
                        .mappings()
                        .one()
                    )
                    assert {key: new[key] for key in old} == old
                    assert (
                        new["attempt_number"] == 1
                        and new["is_current"]
                        and new["supersedes_id"] is None
                    )
                    for table in (
                        "generation_catchup_attempt",
                        "generation_validation_attempt",
                        "plan_generation_activation_attempt",
                        "generation_abandonment",
                    ):
                        assert connection.execute(
                            text(
                                "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid=CAST(:table AS regclass)"
                            ),
                            {"table": "platform." + table},
                        ).scalar_one()
                with pytest.raises(DBAPIError, match="Retain recovery and abandonment evidence"):
                    command.downgrade(config, "0038")
                with scratch.connect() as connection:
                    assert (
                        connection.execute(
                            text("SELECT version_num FROM alembic_version")
                        ).scalar_one()
                        == "0039"
                    )
            finally:
                # The shared fixture teardown queries tables added after 0039.
                command.upgrade(config, "head")
    finally:
        scratch.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_downgrade_refuses_recovery_and_abandonment_history(indexing):
    from test_generation_abandonment import abandon
    from test_generation_recovery import converge, create_c
    from test_plan_generation_activation import pass_validation
    from test_plan_generation_catchup import get_catchup

    target, _ = pass_validation(indexing)
    c1 = get_catchup(indexing).json()
    assert create_c(indexing, c1["catchup_id"]).status_code == 202
    converge(indexing, target)
    assert abandon(indexing, target["generation_id"]).status_code == 201
    path = (
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0039_generation_recovery_and_abandonment.py"
    )
    spec = importlib.util.spec_from_file_location("recovery_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain recovery and abandonment evidence"):
                    migration.downgrade()
        finally:
            transaction.rollback()
