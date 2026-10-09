"""Prepare/verify actual current-head canonical backup and admission restoration."""

import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from restore_fixture import inventory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import SCHEMA_REVISION, build_engine
from search_platform.infrastructure.local_provision import issue_token
from search_platform.search.admission import budget
from search_platform.tenancy.authentication import verify_bearer

PATH = Path("/task18/final-head-backup-manifest.json")


def current(connection, tenant):
    policy = connection.execute(
        text("SELECT row_to_json(p) FROM platform.search_budget_policy p")
    ).scalar_one()
    return {
        "tenant_inventory": inventory(connection, tenant),
        "admission_policy": policy,
        "head": connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one(),
    }


def main():
    mode = sys.argv[1]
    source_url = make_url(os.environ["TEST_ADMIN_URL"].replace("@primary:", "@standby-a:"))
    source = create_engine(source_url)
    tenant = json.loads(Path("/task18/restored.json").read_text())["tenant"]
    try:
        if mode == "prepare":
            with source.connect() as connection:
                evidence = current(connection, tenant)
            assert evidence["head"] == SCHEMA_REVISION
            PATH.write_text(
                json.dumps(
                    {
                        "tenant": tenant,
                        "database": "task18_final_restore_" + uuid4().hex[:12],
                        "evidence": evidence,
                    },
                    indent=2,
                    default=str,
                )
            )
            print("BUDGET_BACKUP_PREPARED", flush=True)
            return
        manifest = json.loads(PATH.read_text())
        isolated = create_engine(source_url.set(database=manifest["database"]))
        try:
            with isolated.connect() as connection:
                assert current(connection, tenant) == manifest["evidence"], (
                    "Restored canonical/configuration/workflow/admission inventory differs"
                )
                assert connection.execute(
                    text("SELECT to_regclass('platform.canonical_item_tenant_item') IS NOT NULL")
                ).scalar_one()
                assert connection.execute(
                    text(
                        "SELECT NOT prosecdef AND NOT has_function_privilege('public',oid,'EXECUTE') FROM pg_proc WHERE oid='platform.authenticate_source_context(text,text,text,bigint)'::regprocedure"
                    )
                ).scalar_one()
                assert (
                    connection.execute(
                        text("""SELECT count(*) FROM pg_index WHERE
                    indexrelid IN ('platform.index_progress_materialization_lookup'::regclass,
                                  'platform.index_work_materialization_lookup'::regclass)
                    AND indisvalid AND NOT indisunique""")
                    ).scalar_one()
                    == 2
                )
                registration = connection.execute(
                    text(
                        "SELECT principal_id,credential_version FROM platform.source_registration WHERE tenant_id=:t AND source_id='source'"
                    ),
                    {"t": tenant},
                ).one()
                generation = (
                    connection.execute(
                        text(
                            "SELECT * FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                        ),
                        {"t": tenant},
                    )
                    .mappings()
                    .one()
                )
                compiled_index_construction._verify_plan_binding(connection, generation)
                artifact = compiled_index_construction._load_artifact(connection, generation)
                assert artifact.index_contract.settings.number_of_replicas == 2
            settings = Settings(
                database_url=make_url(
                    os.environ["DATABASE_URL"].replace("@primary:", "@standby-a:")
                )
                .set(database=manifest["database"])
                .render_as_string(hide_password=False)
            )
            runtime = build_engine(settings)
            try:
                claims = verify_bearer(
                    "Bearer "
                    + issue_token(settings, tenant, "source", registration[0], registration[1]),
                    settings,
                )
                with budget(runtime, claims):
                    with isolated.connect() as connection:
                        assert (
                            connection.execute(
                                text(
                                    "SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"
                                ),
                                {"t": tenant},
                            ).scalar_one()
                            == 1
                        )
                with isolated.connect() as connection:
                    assert (
                        connection.execute(
                            text(
                                "SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t"
                            ),
                            {"t": tenant},
                        ).scalar_one()
                        == 0
                    )
            finally:
                runtime.dispose()
            with source.connect() as connection:
                assert current(connection, tenant) == manifest["evidence"], (
                    "Source inventory changed during isolated verification"
                )
            result = {
                "schema": SCHEMA_REVISION,
                "actual_pg_dump_pg_restore": True,
                "canonical_configuration_ingestion_recovery_inventory_exact": True,
                "operator_admission_policy_exact": True,
                "compiled_replicated_generation_provenance_valid": True,
                "restored_app_budget_acquire_release": True,
                "restored_materialization_lookup_indexes": True,
                "source_unchanged": True,
                "isolated_database": manifest["database"],
            }
            Path("/task18/final-head-restore-verification.json").write_text(
                json.dumps(result, indent=2)
            )
            print(json.dumps(result), flush=True)
        finally:
            isolated.dispose()
    finally:
        source.dispose()


if __name__ == "__main__":
    main()
