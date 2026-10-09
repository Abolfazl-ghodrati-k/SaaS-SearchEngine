"""Fresh install, populated 0040 upgrade, cursor-safe downgrade and reupgrade."""

import os
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text


def test_0041_populated_upgrade_preserves_generation_and_guards_active_sessions(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    name = "profile_migration_" + uuid4().hex
    scratch = create_engine(admin.url.set(database=name))
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        monkeypatch.setenv("DATABASE_URL", scratch.url.render_as_string(hide_password=False))
        command.upgrade(config, "0040")
        generation = uuid4()
        with scratch.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO platform.tenant(tenant_id,placement_bucket) VALUES ('profile-upgrade',0)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO platform.source_registration(tenant_id,source_id,principal_id) VALUES ('profile-upgrade','source','principal')"
                )
            )
            connection.execute(
                text("""INSERT INTO platform.search_generation
              (tenant_id,placement_bucket,generation_id,physical_index) VALUES
              ('profile-upgrade',0,:g,:name)"""),
                {"g": generation, "name": "sp-title-v1-" + generation.hex},
            )
            before = dict(
                connection.execute(
                    text("SELECT * FROM platform.search_generation WHERE generation_id=:g"),
                    {"g": generation},
                )
                .mappings()
                .one()
            )
        command.upgrade(config, "head")
        with scratch.begin() as connection:
            assert (
                dict(
                    connection.execute(
                        text("SELECT * FROM platform.search_generation WHERE generation_id=:g"),
                        {"g": generation},
                    )
                    .mappings()
                    .one()
                )
                == before
            )
            connection.execute(
                text("""INSERT INTO platform.search_cursor
              (placement_bucket,tenant_id,source_id,token_hash,principal_id,credential_version,
               generation_id,generation_version,generation_epoch,compiled_semantic_digest,
               request_hash,results,position,created_at,expires_at) VALUES
              (0,'profile-upgrade','source',:hash,'principal',1,:g,1,1,:digest,:hash,'[]',1,now(),now()+interval '100 seconds')"""),
                {"g": generation, "hash": "0" * 64, "digest": "sha256:" + "0" * 64},
            )
        import pytest
        from sqlalchemy.exc import DBAPIError

        with pytest.raises(DBAPIError, match="Wait for active search cursors"):
            command.downgrade(config, "0040")
        with scratch.begin() as connection:
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == ScriptDirectory.from_config(config).get_current_head()
            )
            connection.execute(
                text(
                    "UPDATE platform.search_cursor SET expires_at=created_at+interval '1 microsecond'"
                )
            )
        command.downgrade(config, "0040")
        with scratch.connect() as connection:
            assert (
                dict(
                    connection.execute(
                        text("SELECT * FROM platform.search_generation WHERE generation_id=:g"),
                        {"g": generation},
                    )
                    .mappings()
                    .one()
                )
                == before
            )
        command.upgrade(config, "head")
        with scratch.connect() as connection:
            assert (
                connection.execute(text("SELECT count(*) FROM platform.search_cursor")).scalar_one()
                == 0
            )
    finally:
        scratch.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
