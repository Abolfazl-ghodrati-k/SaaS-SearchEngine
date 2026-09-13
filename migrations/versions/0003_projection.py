"""Durable projection leases and materialization; no search engine integration."""

import os

from alembic import op
from sqlalchemy import text

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TENANT = "tenant_id = current_setting('app.tenant_id', true)"


def upgrade() -> None:
    # Local role provisioning also works on retained P1.0 volumes. Never grant this
    # role to search_app. No superuser/BYPASSRLS or canonical-content write access.
    password = os.environ["WORKER_DB_PASSWORD"]
    if len(password) < 12:
        raise ValueError("WORKER_DB_PASSWORD must be at least 12 characters")
    op.get_bind().execute(
        text("SELECT set_config('bootstrap.worker_password', :password, true)"),
        {"password": password},
    )
    op.execute("""DO $$ BEGIN
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='search_worker') THEN
            EXECUTE format('CREATE ROLE search_worker LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS',
                           current_setting('bootstrap.worker_password'));
        END IF;
    END $$""")
    op.execute("GRANT USAGE ON SCHEMA platform TO search_worker")
    op.execute("GRANT SELECT ON alembic_version, platform.tenant TO search_worker")
    # Registry enumeration reveals scheduling/placement metadata only. Payloads
    # remain scoped by a transaction-local tenant through role-specific policies.
    op.execute(
        "CREATE POLICY worker_registry ON platform.tenant FOR SELECT TO search_worker USING (true)"
    )
    op.execute(
        "ALTER TABLE platform.canonical_item ADD COLUMN projection_revision bigint NOT NULL DEFAULT 0 CHECK (projection_revision >= 0)"
    )
    op.execute(
        "GRANT SELECT, UPDATE(projection_revision) ON platform.canonical_item TO search_worker"
    )
    op.execute(
        f"CREATE POLICY worker_tenant ON platform.canonical_item TO search_worker USING ({TENANT}) WITH CHECK ({TENANT})"
    )
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_state_check")
    op.execute("""ALTER TABLE platform.outbox
        ADD COLUMN worker_id text,
        ADD COLUMN lease_token uuid,
        ADD COLUMN lease_until timestamptz,
        ADD COLUMN attempts bigint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
        ADD COLUMN next_attempt_at timestamptz NOT NULL DEFAULT now(),
        ADD COLUMN last_error_code text,
        ADD COLUMN last_error_at timestamptz,
        ADD COLUMN completed_at timestamptz,
        ADD COLUMN projected_revision bigint,
        ADD COLUMN projected_head_revision bigint,
        ADD CONSTRAINT outbox_state_check CHECK (state IN ('pending','processing','retry_wait','completed')),
        ADD CONSTRAINT outbox_lease_check CHECK (
            (state='processing' AND worker_id IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
            OR (state<>'processing' AND worker_id IS NULL AND lease_token IS NULL AND lease_until IS NULL)),
        ADD CONSTRAINT outbox_completion_check CHECK (
            (state='completed' AND completed_at IS NOT NULL AND projected_revision > 0 AND projected_revision IS NOT NULL
                AND projected_head_revision >= target_head_revision AND projected_head_revision IS NOT NULL)
            OR (state<>'completed' AND completed_at IS NULL AND projected_revision IS NULL AND projected_head_revision IS NULL))
    """)
    op.execute(
        "GRANT SELECT, UPDATE(state, worker_id, lease_token, lease_until, attempts, next_attempt_at, last_error_code, last_error_at, completed_at, projected_revision, projected_head_revision) ON platform.outbox TO search_worker"
    )
    op.execute(
        f"CREATE POLICY worker_tenant ON platform.outbox TO search_worker USING ({TENANT}) WITH CHECK ({TENANT})"
    )
    op.execute("REVOKE INSERT ON platform.canonical_item, platform.outbox FROM search_app")
    op.execute(
        "GRANT INSERT(placement_bucket,tenant_id,source_id,item_id,incarnation,head_revision,domain_revision,lifecycle,metadata,scope_id,authority_generation,scope_epoch,created_at) ON platform.canonical_item TO search_app"
    )
    op.execute(
        "GRANT INSERT(placement_bucket,tenant_id,source_id,work_id,receipt_id,kind,item_id,incarnation,target_head_revision,placement_epoch,created_at) ON platform.outbox TO search_app"
    )
    op.execute("DROP INDEX platform.outbox_pending")
    op.execute(
        "CREATE INDEX outbox_ready ON platform.outbox (placement_bucket,tenant_id,next_attempt_at,created_at,work_id) WHERE state IN ('pending','retry_wait')"
    )
    op.execute(
        "CREATE INDEX outbox_expired ON platform.outbox (placement_bucket,tenant_id,lease_until,work_id) WHERE state='processing'"
    )
    op.execute("""CREATE TABLE platform.item_materialization (
        placement_bucket smallint NOT NULL,
        tenant_id text NOT NULL,
        item_id text NOT NULL,
        incarnation uuid NOT NULL,
        source_head_revision bigint NOT NULL CHECK (source_head_revision > 0),
        source_domain_revision bigint NOT NULL CHECK (source_domain_revision > 0),
        projection_revision bigint NOT NULL CHECK (projection_revision > 0),
        schema_version text NOT NULL CHECK (schema_version = 'item-title-v1'),
        placement_epoch bigint NOT NULL CHECK (placement_epoch > 0),
        document jsonb NOT NULL,
        content_hash text NOT NULL CHECK (content_hash ~ '^sha256:[0-9a-f]{64}$'),
        dependencies jsonb NOT NULL,
        state text NOT NULL DEFAULT 'complete' CHECK (state='complete'),
        indexing_state text NOT NULL DEFAULT 'pending' CHECK (indexing_state='pending'),
        materialized_at timestamptz NOT NULL,
        PRIMARY KEY (placement_bucket,tenant_id,item_id),
        FOREIGN KEY (tenant_id,placement_bucket) REFERENCES platform.tenant(tenant_id,placement_bucket),
        FOREIGN KEY (placement_bucket,tenant_id,item_id) REFERENCES platform.canonical_item(placement_bucket,tenant_id,item_id)
    ) PARTITION BY HASH (placement_bucket)""")
    for table in ["item_materialization", *[f"item_materialization_b{i}" for i in range(4)]]:
        if table != "item_materialization":
            op.execute(
                f"CREATE TABLE platform.{table} PARTITION OF platform.item_materialization FOR VALUES WITH (MODULUS 4, REMAINDER {table[-1]})"
            )
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY worker_tenant ON platform.{table} TO search_worker USING ({TENANT}) WITH CHECK ({TENANT})"
        )
    op.execute("GRANT SELECT, INSERT, UPDATE ON platform.item_materialization TO search_worker")


def downgrade() -> None:
    # Refuse to erase live progress through a silent downgrade.
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM platform.outbox WHERE state <> 'pending')
           OR EXISTS (SELECT FROM platform.item_materialization) THEN
            RAISE EXCEPTION 'Cannot downgrade with projection progress; restore/reconcile explicitly';
        END IF;
    END $$""")
    op.execute("DROP TABLE platform.item_materialization")
    op.execute("DROP POLICY worker_tenant ON platform.outbox")
    op.execute("REVOKE ALL ON platform.outbox FROM search_worker")
    op.execute("DROP INDEX platform.outbox_ready")
    op.execute("DROP INDEX platform.outbox_expired")
    op.execute(
        "ALTER TABLE platform.outbox DROP CONSTRAINT outbox_lease_check, DROP CONSTRAINT outbox_completion_check, DROP CONSTRAINT outbox_state_check"
    )
    for column in (
        "worker_id",
        "lease_token",
        "lease_until",
        "attempts",
        "next_attempt_at",
        "last_error_code",
        "last_error_at",
        "completed_at",
        "projected_revision",
        "projected_head_revision",
    ):
        op.execute(f"ALTER TABLE platform.outbox DROP COLUMN {column}")
    op.execute(
        "ALTER TABLE platform.outbox ADD CONSTRAINT outbox_state_check CHECK (state='pending')"
    )
    op.execute(
        "CREATE INDEX outbox_pending ON platform.outbox (tenant_id,created_at) WHERE state='pending'"
    )
    op.execute("DROP POLICY worker_tenant ON platform.canonical_item")
    op.execute("REVOKE ALL ON platform.canonical_item FROM search_worker")
    op.execute("ALTER TABLE platform.canonical_item DROP COLUMN projection_revision")
    op.execute("DROP POLICY worker_registry ON platform.tenant")
    op.execute("REVOKE ALL ON platform.tenant, alembic_version FROM search_worker")
    op.execute("REVOKE USAGE ON SCHEMA platform FROM search_worker")
    op.execute("GRANT INSERT ON platform.canonical_item, platform.outbox TO search_app")
    # Login is cluster-scoped and may be used by another local database; retain it.
