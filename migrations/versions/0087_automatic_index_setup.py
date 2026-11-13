"""Durable first-index coordination, scoped to each tenant."""

from alembic import op

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE POLICY automatic_setup_scope ON platform.ownership_scope
      FOR SELECT TO search_worker USING(tenant_id=current_setting('app.tenant_id',true))""")
    # Return only a readiness bit. Bulk rows remain private to their source;
    # granting the scheduler access to complete import payloads is unnecessary.
    op.execute("""CREATE FUNCTION platform.automatic_import_busy(t text) RETURNS boolean
      LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
      SELECT t IS DISTINCT FROM current_setting('app.tenant_id',true)
        OR EXISTS(SELECT FROM platform.bulk_operation WHERE tenant_id=t
          AND state IN ('pending','processing'))
        OR EXISTS(SELECT FROM platform.snapshot_apply WHERE tenant_id=t
          AND status IN ('pending','applying','retry_wait')) $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.automatic_import_busy(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.automatic_import_busy(text) TO search_worker")
    op.execute("""CREATE TABLE platform.automatic_index_setup (
      tenant_id text PRIMARY KEY REFERENCES platform.tenant ON DELETE CASCADE,
      setup_id uuid NOT NULL,
      source_id text NOT NULL,
      registry_id text,
      registry_revision bigint CHECK(registry_revision>0),
      phase text NOT NULL DEFAULT 'configuration' CHECK(phase IN
        ('configuration','compilation','planning','construction','index','rebuild',
         'catchup','validation','activation','ready','needs_attention')),
      generation_id uuid,
      recovery_round integer NOT NULL DEFAULT 0 CHECK(recovery_round BETWEEN 0 AND 20),
      catchup_id uuid, validation_id uuid, activation_attempt_id uuid,
      attempts integer NOT NULL DEFAULT 0 CHECK(attempts>=0),
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      lease_token uuid, lease_until timestamptz,
      last_error_code text CHECK(length(last_error_code)<=128),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration,
      CHECK((registry_id IS NULL)=(registry_revision IS NULL)),
      CHECK((lease_token IS NULL)=(lease_until IS NULL))
    )""")
    op.execute("ALTER TABLE platform.automatic_index_setup ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.automatic_index_setup FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON platform.automatic_index_setup FROM PUBLIC")
    op.execute("GRANT SELECT ON platform.automatic_index_setup TO search_app")
    op.execute("GRANT SELECT,INSERT,UPDATE ON platform.automatic_index_setup TO search_worker")
    op.execute("""CREATE POLICY automatic_setup_tenant ON platform.automatic_index_setup
      USING(tenant_id=current_setting('app.tenant_id',true))
      WITH CHECK(tenant_id=current_setting('app.tenant_id',true))""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.automatic_index_setup)
      THEN RAISE EXCEPTION 'Preserve automatic index setup history before downgrade';
      END IF; END $$""")
    op.execute("DROP TABLE platform.automatic_index_setup")
    op.execute("DROP FUNCTION platform.automatic_import_busy(text)")
    op.execute("DROP POLICY automatic_setup_scope ON platform.ownership_scope")
