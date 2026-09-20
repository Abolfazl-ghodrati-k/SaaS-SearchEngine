"""Durable canonical-scope catch-up for rebuilt generations."""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

TENANT = "tenant_id=current_setting('app.tenant_id',true)"


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.generation_catchup (
      placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,
      generation_epoch bigint NOT NULL,schema_version text NOT NULL,placement_epoch bigint NOT NULL,
      requested_by_source_id text NOT NULL,
      status text NOT NULL DEFAULT 'pending' CHECK (status IN
        ('pending','catching_up','retry_wait','caught_up','superseded','failed')),
      phase text NOT NULL DEFAULT 'capture' CHECK (phase IN ('capture','scan','drain','converge','done')),
      starting_boundary jsonb NOT NULL CHECK (jsonb_typeof(starting_boundary)='array'),
      target_boundary jsonb NOT NULL CHECK (jsonb_typeof(target_boundary)='array'),
      changed_scopes jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(changed_scopes)='array'),
      scope_index integer NOT NULL DEFAULT 0 CHECK (scope_index>=0),
      cursor_item_id text NOT NULL DEFAULT '',batch_size integer NOT NULL DEFAULT 100
        CHECK (batch_size BETWEEN 1 AND 1000),pass_count bigint NOT NULL DEFAULT 0,
      processed_count bigint NOT NULL DEFAULT 0,enqueued_count bigint NOT NULL DEFAULT 0,
      requirement_update_count bigint NOT NULL DEFAULT 0,attempts bigint NOT NULL DEFAULT 0,
      worker_id text,lease_token uuid,lease_until timestamptz,
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),last_error_code text,
      requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),started_at timestamptz,
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),completed_at timestamptz,
      PRIMARY KEY (placement_bucket,tenant_id,generation_id),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.generation_rebuild ON DELETE RESTRICT,
      CHECK ((status='catching_up')=(worker_id IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL)),
      CHECK ((status IN ('caught_up','superseded','failed'))=(completed_at IS NOT NULL))
    )""")
    op.execute("""CREATE INDEX generation_catchup_due ON platform.generation_catchup
      (tenant_id,next_attempt_at,requested_at,generation_id)
      WHERE status IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX generation_catchup_expired ON platform.generation_catchup
      (tenant_id,lease_until,generation_id) WHERE status='catching_up'""")
    op.execute("ALTER TABLE platform.generation_catchup ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_catchup FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY generation_catchup_app ON platform.generation_catchup TO search_app
      USING (tenant_id=current_setting('app.tenant_id',true)
        AND requested_by_source_id=current_setting('app.source_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true)
        AND requested_by_source_id=current_setting('app.source_id',true))""")
    op.execute(
        f"CREATE POLICY generation_catchup_worker ON platform.generation_catchup "
        f"TO search_worker USING ({TENANT}) WITH CHECK ({TENANT})"
    )
    op.execute("GRANT SELECT,INSERT ON platform.generation_catchup TO search_app")
    op.execute("""GRANT UPDATE(status,phase,next_attempt_at,last_error_code,updated_at,completed_at)
      ON platform.generation_catchup TO search_app""")
    op.execute("GRANT SELECT ON platform.generation_catchup TO search_worker")
    op.execute("""GRANT UPDATE(status,phase,target_boundary,changed_scopes,scope_index,
      cursor_item_id,pass_count,processed_count,enqueued_count,requirement_update_count,
      attempts,worker_id,lease_token,lease_until,next_attempt_at,last_error_code,
      started_at,updated_at,completed_at) ON platform.generation_catchup TO search_worker""")
    op.execute("""CREATE FUNCTION platform.lock_generation_catchup_boundary(p_tenant text)
      RETURNS TABLE(source_id text,scope_id text,mutation_revision bigint,
        authority_generation bigint,scope_epoch bigint,lifecycle_allowed boolean,placement_epoch bigint)
      LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
        SELECT s.source_id,s.scope_id,s.mutation_revision,s.authority_generation,s.scope_epoch,
               s.lifecycle_allowed,t.placement_epoch
        FROM platform.ownership_scope s JOIN platform.tenant t USING (tenant_id)
        WHERE s.tenant_id=p_tenant AND p_tenant=current_setting('app.tenant_id',true)
        ORDER BY s.source_id,s.scope_id FOR UPDATE OF s
      $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.lock_generation_catchup_boundary FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.lock_generation_catchup_boundary TO search_worker"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.generation_catchup) THEN
      RAISE EXCEPTION 'Retain generation catch-up evidence'; END IF; END $$""")
    op.execute("DROP FUNCTION platform.lock_generation_catchup_boundary")
    op.execute("DROP TABLE platform.generation_catchup")
