"""Recovery index roundtrip preserves durable intents and forced RLS."""

import os
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from test_acceptance import body

from search_platform.canonical_acceptance.service import accept_item
from search_platform.configuration.settings import Settings
from search_platform.contracts.acceptance import ItemCreate
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.tenancy.authentication import verify_bearer


def test_populated_outbox_identity_index_roundtrip(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    name = "outbox_identity_" + uuid4().hex
    scratch = create_engine(admin.url.set(database=name))
    runtime = create_engine(os.environ["DATABASE_URL"]).url.set(database=name)
    app = create_engine(runtime)
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
        monkeypatch.setenv("DATABASE_URL", scratch.url.render_as_string(hide_password=False))
        command.upgrade(config, "0069")
        tenant = "outbox-identity"
        principal, version = provision(scratch, tenant, "source")
        settings = Settings()
        claims = verify_bearer(
            "Bearer " + issue_token(settings, tenant, "source", principal, version), settings
        )
        accept_item(app, claims, ItemCreate.model_validate(body()), "index-roundtrip")
        with scratch.connect() as c:
            before = c.execute(
                text("SELECT to_jsonb(o)-'kafka_replay_seed' FROM platform.outbox o")
            ).scalar_one()
        # Transport replay provenance is added independently of the original
        # canonical intent; all pre-existing source fields must remain exact.
        for revision in ("head", "0069", "head"):
            (command.downgrade if revision == "0069" else command.upgrade)(config, revision)
            with scratch.connect() as c:
                assert (
                    c.execute(
                        text("SELECT to_jsonb(o)-'kafka_replay_seed' FROM platform.outbox o")
                    ).scalar_one()
                    == before
                )
                indexes = (
                    c.execute(
                        text(
                            "SELECT indexdef FROM pg_indexes WHERE schemaname='platform' AND indexname='outbox_canonical_identity'"
                        )
                    )
                    .scalars()
                    .all()
                )
                assert bool(indexes) is (revision == "head")
                assert c.execute(
                    text(
                        "SELECT relforcerowsecurity FROM pg_class WHERE oid='platform.outbox'::regclass"
                    )
                ).scalar_one()
    finally:
        app.dispose()
        scratch.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
