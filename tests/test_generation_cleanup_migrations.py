"""Qualify fresh installation and the real 0037/0038 boundary in private databases."""

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text


@pytest.mark.parametrize("initial", ["0037", "head"])
def test_cleanup_migration_fresh_upgrade_downgrade_reupgrade(monkeypatch, initial):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    name = "cleanup_migration_" + uuid4().hex
    scratch_url = admin.url.set(database=name)
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    scratch = create_engine(scratch_url)
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        monkeypatch.setenv("DATABASE_URL", scratch_url.render_as_string(hide_password=False))
        command.upgrade(config, initial)
        command.upgrade(config, "head")
        with scratch.connect() as connection:
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == ScriptDirectory.from_config(config).get_current_head()
            )
            assert (
                connection.execute(
                    text("SELECT count(*) FROM platform.generation_cleanup")
                ).scalar_one()
                == 0
            )
            assert connection.execute(
                text(
                    "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid='platform.generation_cleanup'::regclass"
                )
            ).scalar_one()
        command.downgrade(config, "0037")
        with scratch.connect() as connection:
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "0037"
            )
            assert (
                connection.execute(
                    text("SELECT to_regclass('platform.generation_cleanup')")
                ).scalar_one()
                is None
            )
            assert connection.execute(
                text("SELECT to_regclass('platform.generation_retirement')")
            ).scalar_one()
        command.upgrade(config, "0038")
        with scratch.connect() as connection:
            assert (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                == "0038"
            )
            assert (
                connection.execute(
                    text("SELECT count(*) FROM platform.generation_cleanup")
                ).scalar_one()
                == 0
            )
    finally:
        scratch.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
