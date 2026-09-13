"""Append-only projection status evidence required by the frozen receipt contract."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.projection_transition (
        placement_bucket smallint NOT NULL, tenant_id text NOT NULL, work_id uuid NOT NULL,
        attempt bigint NOT NULL CHECK (attempt >= 0),
        state text NOT NULL CHECK (state IN ('pending','processing','retry_wait','completed')),
        actor text NOT NULL, reason text NOT NULL, happened_at timestamptz NOT NULL,
        projection_revision bigint,
        PRIMARY KEY (placement_bucket,tenant_id,work_id,attempt,state),
        FOREIGN KEY (placement_bucket,tenant_id,work_id) REFERENCES platform.outbox(placement_bucket,tenant_id,work_id)
    ) PARTITION BY HASH (placement_bucket)""")
    for table in ["projection_transition", *[f"projection_transition_b{i}" for i in range(4)]]:
        if table != "projection_transition":
            op.execute(
                f"CREATE TABLE platform.{table} PARTITION OF platform.projection_transition FOR VALUES WITH (MODULUS 4, REMAINDER {table[-1]})"
            )
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY worker_tenant ON platform.{table} TO search_worker "
            "USING (tenant_id=current_setting('app.tenant_id',true)) "
            "WITH CHECK (tenant_id=current_setting('app.tenant_id',true))"
        )
    op.execute("GRANT SELECT,INSERT ON platform.projection_transition TO search_worker")
    # Preserve existing state explicitly as a baseline; do not invent past attempts.
    op.execute("""INSERT INTO platform.projection_transition
        SELECT placement_bucket,tenant_id,work_id,attempts,state,'migration','migration_baseline',
               clock_timestamp(),projected_revision FROM platform.outbox""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM platform.projection_transition WHERE reason<>'migration_baseline') THEN
            RAISE EXCEPTION 'Cannot erase projection audit history through downgrade';
        END IF;
    END $$""")
    op.execute("DROP TABLE platform.projection_transition")
