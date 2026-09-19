"""Durable bounded canonical projection reconciliation and repair intents."""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.reconciliation_cursor (
        placement_bucket smallint NOT NULL,tenant_id text NOT NULL,source_id text NOT NULL,
        last_item_id text NOT NULL DEFAULT '',cycle bigint NOT NULL DEFAULT 0,
        updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY (placement_bucket,tenant_id,source_id),
        FOREIGN KEY (tenant_id,placement_bucket) REFERENCES platform.tenant(tenant_id,placement_bucket)
    )""")
    op.execute("""CREATE TABLE platform.reconciliation_work (
        placement_bucket smallint NOT NULL,tenant_id text NOT NULL,source_id text NOT NULL,
        work_id uuid NOT NULL,item_id text NOT NULL,incarnation uuid NOT NULL,
        canonical_head_revision bigint NOT NULL CHECK (canonical_head_revision>0),
        desired_lifecycle text NOT NULL CHECK (desired_lifecycle IN ('unpublished','active','tombstoned')),
        generation_id uuid,generation_epoch bigint,
        reason text NOT NULL,
        state text NOT NULL DEFAULT 'pending' CHECK (state IN
          ('pending','processing','retry_wait','healthy','repair_enqueued','waiting','superseded','quarantined')),
        worker_id text,lease_token uuid,lease_until timestamptz,
        attempts bigint NOT NULL DEFAULT 0 CHECK (attempts>=0),
        next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        first_failure_at timestamptz,last_failure_at timestamptz,last_error_code text,
        observed_state jsonb NOT NULL DEFAULT '{}'::jsonb,
        repair_action jsonb NOT NULL DEFAULT '{}'::jsonb,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),completed_at timestamptz,
        PRIMARY KEY (placement_bucket,tenant_id,work_id),
        FOREIGN KEY (tenant_id,placement_bucket) REFERENCES platform.tenant(tenant_id,placement_bucket),
        CHECK ((state='processing' AND worker_id IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
          OR (state<>'processing' AND worker_id IS NULL AND lease_token IS NULL AND lease_until IS NULL)),
        CHECK ((state IN ('healthy','repair_enqueued','superseded','quarantined'))=(completed_at IS NOT NULL))
    ) PARTITION BY HASH (placement_bucket)""")
    for i in range(4):
        op.execute(
            f"CREATE TABLE platform.reconciliation_work_b{i} PARTITION OF "
            f"platform.reconciliation_work FOR VALUES WITH (MODULUS 4,REMAINDER {i})"
        )
    op.execute("""CREATE UNIQUE INDEX reconciliation_identity ON platform.reconciliation_work
        (placement_bucket,tenant_id,item_id,incarnation,canonical_head_revision,
         COALESCE(generation_id,'00000000-0000-0000-0000-000000000000'::uuid))""")
    op.execute("""CREATE INDEX reconciliation_due ON platform.reconciliation_work
        (tenant_id,next_attempt_at,item_id,work_id) WHERE state IN ('pending','retry_wait','waiting')""")
    op.execute("""CREATE INDEX reconciliation_expired ON platform.reconciliation_work
        (tenant_id,lease_until,work_id) WHERE state='processing'""")
    op.execute("""CREATE INDEX canonical_reconciliation_scan ON platform.canonical_item
        (tenant_id,source_id,item_id) INCLUDE (incarnation,head_revision,lifecycle)""")
    for table in ("reconciliation_cursor", "reconciliation_work"):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY worker_tenant ON platform.{table} TO search_worker "
            "USING (tenant_id=current_setting('app.tenant_id',true)) "
            "WITH CHECK (tenant_id=current_setting('app.tenant_id',true))"
        )
        op.execute(f"GRANT SELECT,INSERT,UPDATE ON platform.{table} TO search_worker")
    op.execute("GRANT SELECT ON platform.source_registration TO search_worker")
    op.execute("""CREATE POLICY reconciliation_worker_tenant ON platform.source_registration
        FOR SELECT TO search_worker USING
        (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_origin_check")
    op.execute("ALTER TABLE platform.outbox ADD COLUMN reconciliation_id uuid")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_origin_check CHECK (
        (receipt_id IS NOT NULL)::int+(publication_id IS NOT NULL)::int+
        (reconciliation_id IS NOT NULL)::int=1)""")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_reconciliation_fkey
        FOREIGN KEY (placement_bucket,tenant_id,reconciliation_id)
        REFERENCES platform.reconciliation_work(placement_bucket,tenant_id,work_id)""")
    op.execute("""CREATE UNIQUE INDEX outbox_reconciliation_origin ON platform.outbox
        (placement_bucket,tenant_id,reconciliation_id) WHERE reconciliation_id IS NOT NULL""")
    op.execute("""GRANT INSERT (placement_bucket,tenant_id,source_id,work_id,reconciliation_id,kind,
        item_id,incarnation,target_head_revision,placement_epoch,created_at) ON platform.outbox
        TO search_worker""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.reconciliation_work) THEN
        RAISE EXCEPTION 'Retain reconciliation evidence before downgrade'; END IF; END $$""")
    op.execute("DROP INDEX platform.outbox_reconciliation_origin")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_reconciliation_fkey")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_origin_check")
    op.execute("ALTER TABLE platform.outbox DROP COLUMN reconciliation_id")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_origin_check CHECK (
        (receipt_id IS NOT NULL AND publication_id IS NULL)
        OR (receipt_id IS NULL AND publication_id IS NOT NULL))""")
    op.execute("DROP INDEX platform.canonical_reconciliation_scan")
    op.execute("DROP POLICY reconciliation_worker_tenant ON platform.source_registration")
    op.execute("REVOKE SELECT ON platform.source_registration FROM search_worker")
    op.execute("DROP TABLE platform.reconciliation_work")
    op.execute("DROP TABLE platform.reconciliation_cursor")
