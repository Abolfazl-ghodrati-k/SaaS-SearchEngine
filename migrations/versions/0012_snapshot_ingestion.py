"""Durable resumable snapshot staging; no canonical publication."""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

SOURCE = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"


def secure(table: str) -> None:
    op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY snapshot_source ON platform.{table} USING ({SOURCE}) WITH CHECK ({SOURCE})"
    )


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.snapshot (
        placement_bucket smallint NOT NULL,tenant_id text NOT NULL,source_id text NOT NULL,
        snapshot_id text NOT NULL CHECK (length(snapshot_id) BETWEEN 1 AND 128),
        scope_id text NOT NULL,authority_generation bigint NOT NULL CHECK (authority_generation>0),
        scope_epoch bigint NOT NULL CHECK (scope_epoch>0),
        create_hash text NOT NULL CHECK (create_hash ~ '^sha256:[0-9a-f]{64}$'),
        status text NOT NULL DEFAULT 'receiving' CHECK (status IN ('receiving','ready','failed')),
        expected_chunk_count integer CHECK (expected_chunk_count BETWEEN 1 AND 1000),
        expected_item_count bigint CHECK (expected_item_count BETWEEN 0 AND 100000),
        manifest_hash text CHECK (manifest_hash ~ '^sha256:[0-9a-f]{64}$'),
        failure_reason text,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        completed_at timestamptz,
        PRIMARY KEY (placement_bucket,tenant_id,source_id,snapshot_id),
        FOREIGN KEY (tenant_id,placement_bucket) REFERENCES platform.tenant(tenant_id,placement_bucket),
        FOREIGN KEY (tenant_id,source_id) REFERENCES platform.source_registration,
        FOREIGN KEY (tenant_id,scope_id) REFERENCES platform.ownership_scope,
        CHECK ((status='ready')=(completed_at IS NOT NULL)),
        CHECK (status<>'ready' OR (expected_chunk_count IS NOT NULL
          AND expected_item_count IS NOT NULL AND manifest_hash IS NOT NULL))
    )""")
    op.execute("""CREATE TABLE platform.snapshot_chunk (
        placement_bucket smallint NOT NULL,tenant_id text NOT NULL,source_id text NOT NULL,
        snapshot_id text NOT NULL,chunk_number integer NOT NULL CHECK (chunk_number BETWEEN 0 AND 999),
        content_hash text NOT NULL CHECK (content_hash ~ '^sha256:[0-9a-f]{64}$'),
        item_count integer NOT NULL CHECK (item_count BETWEEN 1 AND 100),
        accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY (placement_bucket,tenant_id,source_id,snapshot_id,chunk_number),
        FOREIGN KEY (placement_bucket,tenant_id,source_id,snapshot_id) REFERENCES platform.snapshot
    )""")
    op.execute("""CREATE TABLE platform.snapshot_item (
        placement_bucket smallint NOT NULL,tenant_id text NOT NULL,source_id text NOT NULL,
        snapshot_id text NOT NULL,chunk_number integer NOT NULL,item_id text NOT NULL
          CHECK (length(item_id) BETWEEN 1 AND 128),payload jsonb NOT NULL
          CHECK (jsonb_typeof(payload)='object'),item_hash text NOT NULL
          CHECK (item_hash ~ '^sha256:[0-9a-f]{64}$'),
        PRIMARY KEY (placement_bucket,tenant_id,source_id,snapshot_id,item_id),
        FOREIGN KEY (placement_bucket,tenant_id,source_id,snapshot_id,chunk_number)
          REFERENCES platform.snapshot_chunk
    )""")
    op.execute("""CREATE INDEX snapshot_abandoned ON platform.snapshot
        (status,created_at) WHERE status='receiving'""")
    op.execute("""CREATE INDEX snapshot_chunk_resume ON platform.snapshot_chunk
        (tenant_id,source_id,snapshot_id,chunk_number)""")
    for table in ("snapshot", "snapshot_chunk", "snapshot_item"):
        secure(table)
        op.execute(f"GRANT SELECT,INSERT ON platform.{table} TO search_app")
    op.execute("""GRANT UPDATE (status,expected_chunk_count,expected_item_count,
        manifest_hash,failure_reason,completed_at) ON platform.snapshot TO search_app""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.snapshot) THEN
        RAISE EXCEPTION 'Retain staged snapshot evidence before downgrade'; END IF; END $$""")
    for table in ("snapshot_item", "snapshot_chunk", "snapshot"):
        op.execute(f"DROP TABLE platform.{table}")
