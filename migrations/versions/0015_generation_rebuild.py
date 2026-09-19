"""Durable canonical-materialization baseline rebuild jobs."""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

TENANT = "tenant_id=current_setting('app.tenant_id',true)"


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.generation_rebuild (
      placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,
      generation_epoch bigint NOT NULL,schema_version text NOT NULL,
      status text NOT NULL DEFAULT 'pending' CHECK (status IN
        ('pending','rebuilding','retry_wait','rebuilt','superseded','failed')),
      phase text NOT NULL DEFAULT 'scan' CHECK (phase IN ('scan','done')),
      boundary jsonb NOT NULL,cursor_item_id text NOT NULL DEFAULT '',batch_size integer NOT NULL DEFAULT 100
        CHECK (batch_size BETWEEN 1 AND 1000),
      processed_count bigint NOT NULL DEFAULT 0, enqueued_count bigint NOT NULL DEFAULT 0,
      attempts bigint NOT NULL DEFAULT 0,worker_id text,lease_token uuid,lease_until timestamptz,
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),last_error_code text,
      requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),started_at timestamptz,
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),completed_at timestamptz,
      PRIMARY KEY (placement_bucket,tenant_id,generation_id),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id) REFERENCES platform.search_generation,
      CHECK ((status='rebuilding')=(worker_id IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL)),
      CHECK ((status IN ('rebuilt','superseded','failed'))=(completed_at IS NOT NULL))
    )""")
    op.execute("""CREATE INDEX generation_rebuild_due ON platform.generation_rebuild
      (placement_bucket,tenant_id,next_attempt_at,requested_at,generation_id)
      WHERE status IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX generation_rebuild_expired ON platform.generation_rebuild
      (placement_bucket,tenant_id,lease_until,generation_id) WHERE status='rebuilding'""")
    op.execute("ALTER TABLE platform.generation_rebuild ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_rebuild FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY generation_rebuild_app ON platform.generation_rebuild TO search_app USING ({TENANT}) WITH CHECK ({TENANT})"
    )
    op.execute(
        f"CREATE POLICY generation_rebuild_worker ON platform.generation_rebuild TO search_worker USING ({TENANT}) WITH CHECK ({TENANT})"
    )
    op.execute("GRANT SELECT,INSERT ON platform.generation_rebuild TO search_app")
    op.execute("GRANT SELECT ON platform.generation_rebuild TO search_worker")
    op.execute("""GRANT UPDATE(status,phase,cursor_item_id,processed_count,enqueued_count,attempts,worker_id,
      lease_token,lease_until,next_attempt_at,last_error_code,started_at,updated_at,completed_at)
      ON platform.generation_rebuild TO search_worker""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.generation_rebuild) THEN
      RAISE EXCEPTION 'Retain generation rebuild evidence'; END IF; END $$""")
    op.execute("DROP TABLE platform.generation_rebuild")
