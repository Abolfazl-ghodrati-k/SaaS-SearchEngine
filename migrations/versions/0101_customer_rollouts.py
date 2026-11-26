"""Durable customer-requested configuration deployment, using fenced lifecycle stages."""

from alembic import op

revision = "0101"
down_revision = "0100"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().info.get("legacy_customer_revision") == "0092":
        return
    op.execute("""CREATE TABLE platform.customer_search_rollout (
      tenant_id text NOT NULL REFERENCES platform.tenant ON DELETE CASCADE,
      rollout_id uuid NOT NULL, setup_id uuid NOT NULL,
      source_id text NOT NULL, registry_id text NOT NULL, registry_revision bigint NOT NULL,
      facet_policy jsonb NOT NULL, request_digest text NOT NULL,
      baseline_generation uuid, generation_id uuid,
      phase text NOT NULL DEFAULT 'compilation' CHECK(phase IN
        ('compilation','planning','construction','index','rebuild','catchup',
         'validation','activation','ready','needs_attention')),
      recovery_round integer NOT NULL DEFAULT 0 CHECK(recovery_round BETWEEN 0 AND 20),
      catchup_id uuid, validation_id uuid, activation_attempt_id uuid,
      attempts integer NOT NULL DEFAULT 0,
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      lease_token uuid, lease_until timestamptz, last_error_code text,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,rollout_id),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration,
      FOREIGN KEY(tenant_id,registry_id,registry_revision)
        REFERENCES platform.lexical_registry_revision(tenant_id,registry_id,revision),
      CHECK((lease_token IS NULL)=(lease_until IS NULL))
    )""")
    op.execute("""CREATE UNIQUE INDEX customer_rollout_one_running ON
      platform.customer_search_rollout(tenant_id) WHERE phase NOT IN ('ready','needs_attention')""")
    op.execute("ALTER TABLE platform.customer_search_rollout ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.customer_search_rollout FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON platform.customer_search_rollout FROM PUBLIC")
    op.execute("GRANT SELECT,INSERT ON platform.customer_search_rollout TO search_app")
    op.execute("GRANT SELECT,UPDATE ON platform.customer_search_rollout TO search_worker")
    op.execute("""CREATE POLICY customer_rollout_tenant ON platform.customer_search_rollout
      USING(tenant_id=current_setting('app.tenant_id',true))
      WITH CHECK(tenant_id=current_setting('app.tenant_id',true))""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.customer_search_rollout)
      THEN RAISE EXCEPTION 'Preserve customer rollout history before downgrade'; END IF; END $$""")
    op.execute("DROP TABLE platform.customer_search_rollout")
