"""Durable generation-bound search visibility acknowledgement."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.visibility_work (
        placement_bucket smallint NOT NULL, tenant_id text NOT NULL, generation_id uuid NOT NULL,
        item_id text NOT NULL, projection_revision bigint NOT NULL CHECK (projection_revision>0),
        generation_epoch bigint NOT NULL, incarnation uuid NOT NULL, canonical_revision bigint NOT NULL,
        materialization_hash text NOT NULL, document_hash text NOT NULL,
        state text NOT NULL DEFAULT 'pending' CHECK (state IN
          ('pending','processing','retry_wait','completed','cancelled','quarantined')),
        worker_id text, lease_token uuid, lease_until timestamptz,
        attempts bigint NOT NULL DEFAULT 0, next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        last_error_code text, completed_at timestamptz,
        PRIMARY KEY (placement_bucket,tenant_id,generation_id,item_id,projection_revision),
        FOREIGN KEY (placement_bucket,tenant_id,generation_id,item_id,projection_revision)
          REFERENCES platform.index_work,
        CHECK ((state='processing' AND worker_id IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
          OR (state<>'processing' AND worker_id IS NULL AND lease_token IS NULL AND lease_until IS NULL)),
        CHECK ((state='completed')=(completed_at IS NOT NULL))
    ) PARTITION BY HASH (placement_bucket)""")
    op.execute(
        "CREATE INDEX visibility_work_due ON platform.visibility_work (tenant_id,next_attempt_at) WHERE state IN ('pending','retry_wait')"
    )
    op.execute(
        "CREATE INDEX visibility_work_expired ON platform.visibility_work (tenant_id,lease_until) WHERE state='processing'"
    )
    op.execute("""CREATE TABLE platform.visibility_progress (
        placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,item_id text NOT NULL,
        projection_revision bigint NOT NULL,canonical_revision bigint NOT NULL,incarnation uuid NOT NULL,
        materialization_hash text NOT NULL,document_hash text NOT NULL,visible_at timestamptz NOT NULL,
        PRIMARY KEY (placement_bucket,tenant_id,generation_id,item_id),
        FOREIGN KEY (placement_bucket,tenant_id,generation_id,item_id) REFERENCES platform.index_progress
    ) PARTITION BY HASH (placement_bucket)""")
    op.execute("""CREATE TABLE platform.visibility_transition (
        placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,item_id text NOT NULL,
        projection_revision bigint NOT NULL,attempt bigint NOT NULL,state text NOT NULL,actor text NOT NULL,
        reason text NOT NULL,happened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY (placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempt,state),
        FOREIGN KEY (placement_bucket,tenant_id,generation_id,item_id,projection_revision)
          REFERENCES platform.visibility_work
    ) PARTITION BY HASH (placement_bucket)""")
    for table in ("visibility_work", "visibility_progress", "visibility_transition"):
        children = [table]
        for i in range(4):
            child = f"{table}_b{i}"
            op.execute(
                f"CREATE TABLE platform.{child} PARTITION OF platform.{table} FOR VALUES WITH (MODULUS 4,REMAINDER {i})"
            )
            children.append(child)
        for child in children:
            op.execute(f"ALTER TABLE platform.{child} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE platform.{child} FORCE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY worker_tenant ON platform.{child} TO search_worker USING (tenant_id=current_setting('app.tenant_id',true)) WITH CHECK (tenant_id=current_setting('app.tenant_id',true))"
            )
        op.execute(f"GRANT SELECT,INSERT ON platform.{table} TO search_worker")
    op.execute("""GRANT UPDATE (state,worker_id,lease_token,lease_until,attempts,next_attempt_at,
        last_error_code,completed_at) ON platform.visibility_work TO search_worker""")
    op.execute("""GRANT UPDATE (projection_revision,canonical_revision,incarnation,materialization_hash,
        document_hash,visible_at) ON platform.visibility_progress TO search_worker""")
    for table in ("visibility_work", "visibility_progress"):
        op.execute(f"GRANT SELECT ON platform.{table} TO search_app")
        op.execute(
            f"CREATE POLICY api_tenant ON platform.{table} FOR SELECT TO search_app USING (tenant_id=current_setting('app.tenant_id',true))"
        )


def downgrade() -> None:
    for table in ("visibility_transition", "visibility_progress", "visibility_work"):
        op.execute(f"DROP TABLE platform.{table}")
