"""Canonical-driven generation rebuild correctness and completion proof."""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

TENANT = "tenant_id=current_setting('app.tenant_id',true)"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE platform.generation_rebuild DROP CONSTRAINT generation_rebuild_phase_check"
    )
    op.execute("""ALTER TABLE platform.generation_rebuild
      ADD CONSTRAINT generation_rebuild_phase_check CHECK (phase IN ('scan','drain','done'))""")
    op.execute("""ALTER TABLE platform.generation_rebuild
      ADD COLUMN placement_epoch bigint,
      ADD COLUMN requested_by_source_id text""")
    op.execute("""UPDATE platform.generation_rebuild r SET
      placement_epoch=t.placement_epoch,
      requested_by_source_id=(SELECT s.source_id FROM platform.ownership_scope s
        WHERE s.tenant_id=r.tenant_id AND s.lifecycle_allowed ORDER BY s.scope_id LIMIT 1),
      boundary='[]'::jsonb,status='failed',phase='done',last_error_code='LEGACY_BOUNDARY_INVALID',
      completed_at=clock_timestamp(),updated_at=clock_timestamp(),
      worker_id=NULL,lease_token=NULL,lease_until=NULL
      FROM platform.tenant t WHERE t.tenant_id=r.tenant_id""")
    op.execute("ALTER TABLE platform.generation_rebuild ALTER COLUMN placement_epoch SET NOT NULL")
    op.execute("""ALTER TABLE platform.generation_rebuild ADD CONSTRAINT generation_rebuild_boundary_check
      CHECK (jsonb_typeof(boundary)='array')""")

    op.execute("DROP POLICY generation_rebuild_app ON platform.generation_rebuild")
    op.execute("""CREATE POLICY generation_rebuild_app ON platform.generation_rebuild TO search_app
      USING (tenant_id=current_setting('app.tenant_id',true)
        AND requested_by_source_id=current_setting('app.source_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true)
        AND requested_by_source_id=current_setting('app.source_id',true))""")

    op.execute("""CREATE TABLE platform.generation_rebuild_item (
      placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,
      item_id text NOT NULL,required_projection_revision bigint NOT NULL CHECK (required_projection_revision>0),
      required_canonical_revision bigint NOT NULL CHECK (required_canonical_revision>0),
      required_incarnation uuid NOT NULL,required_materialization_hash text NOT NULL,
      recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (placement_bucket,tenant_id,generation_id,item_id),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.generation_rebuild ON DELETE RESTRICT
    )""")
    op.execute("ALTER TABLE platform.generation_rebuild_item ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_rebuild_item FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY generation_rebuild_item_worker ON platform.generation_rebuild_item "
        f"TO search_worker USING ({TENANT}) WITH CHECK ({TENANT})"
    )
    op.execute("GRANT SELECT,INSERT,UPDATE ON platform.generation_rebuild_item TO search_worker")

    op.execute("DROP INDEX platform.generation_rebuild_due")
    op.execute("DROP INDEX platform.generation_rebuild_expired")
    op.execute("""CREATE INDEX generation_rebuild_due ON platform.generation_rebuild
      (tenant_id,next_attempt_at,requested_at,generation_id)
      WHERE status IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX generation_rebuild_expired ON platform.generation_rebuild
      (tenant_id,lease_until,generation_id) WHERE status='rebuilding'""")

    # Definer functions expose only the fenced lock/read operations needed by each role;
    # direct ownership-scope RLS and column privileges remain unchanged.
    op.execute("DROP POLICY IF EXISTS generation_rebuild_scope_worker ON platform.ownership_scope")
    op.execute("""CREATE FUNCTION platform.capture_generation_rebuild_boundary(
      p_tenant text,p_source text)
      RETURNS TABLE(source_id text,scope_id text,mutation_revision bigint,
        authority_generation bigint,scope_epoch bigint,placement_epoch bigint)
      LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
        SELECT s.source_id,s.scope_id,s.mutation_revision,s.authority_generation,s.scope_epoch,
               t.placement_epoch
        FROM platform.ownership_scope s JOIN platform.tenant t USING (tenant_id)
        WHERE s.tenant_id=p_tenant
          AND p_tenant=current_setting('app.tenant_id',true)
          AND p_source=current_setting('app.source_id',true)
          AND EXISTS (SELECT 1 FROM platform.ownership_scope a
            WHERE a.tenant_id=p_tenant AND a.source_id=p_source AND a.lifecycle_allowed)
        ORDER BY s.scope_id FOR UPDATE OF s
      $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.capture_generation_rebuild_boundary FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.capture_generation_rebuild_boundary TO search_app"
    )
    op.execute("""CREATE FUNCTION platform.lock_generation_rebuild_boundary(p_tenant text)
      RETURNS TABLE(source_id text,scope_id text,authority_generation bigint,
        scope_epoch bigint,lifecycle_allowed boolean)
      LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
        SELECT s.source_id,s.scope_id,s.authority_generation,s.scope_epoch,s.lifecycle_allowed
        FROM platform.ownership_scope s
        WHERE s.tenant_id=p_tenant
          AND p_tenant=current_setting('app.tenant_id',true)
        ORDER BY s.scope_id FOR UPDATE OF s
      $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.lock_generation_rebuild_boundary FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.lock_generation_rebuild_boundary TO search_worker"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.generation_rebuild_item)
      OR EXISTS (SELECT FROM platform.generation_rebuild WHERE phase='drain') THEN
      RAISE EXCEPTION 'Retain generation rebuild completion evidence'; END IF; END $$""")
    op.execute("DROP FUNCTION IF EXISTS platform.lock_generation_rebuild_boundary")
    op.execute("DROP FUNCTION IF EXISTS platform.capture_generation_rebuild_boundary")
    op.execute("DROP POLICY IF EXISTS generation_rebuild_scope_worker ON platform.ownership_scope")
    op.execute("DROP TABLE platform.generation_rebuild_item")
    op.execute("DROP INDEX platform.generation_rebuild_due")
    op.execute("DROP INDEX platform.generation_rebuild_expired")
    op.execute("""CREATE INDEX generation_rebuild_due ON platform.generation_rebuild
      (placement_bucket,tenant_id,next_attempt_at,requested_at,generation_id)
      WHERE status IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX generation_rebuild_expired ON platform.generation_rebuild
      (placement_bucket,tenant_id,lease_until,generation_id) WHERE status='rebuilding'""")
    op.execute("DROP POLICY generation_rebuild_app ON platform.generation_rebuild")
    op.execute(
        f"CREATE POLICY generation_rebuild_app ON platform.generation_rebuild TO search_app "
        f"USING ({TENANT}) WITH CHECK ({TENANT})"
    )
    op.execute(
        "ALTER TABLE platform.generation_rebuild DROP CONSTRAINT generation_rebuild_boundary_check"
    )
    op.execute("""ALTER TABLE platform.generation_rebuild
      DROP COLUMN placement_epoch,DROP COLUMN requested_by_source_id""")
    op.execute(
        "ALTER TABLE platform.generation_rebuild DROP CONSTRAINT generation_rebuild_phase_check"
    )
    op.execute("""ALTER TABLE platform.generation_rebuild ADD CONSTRAINT generation_rebuild_phase_check
      CHECK (phase IN ('scan','done'))""")
