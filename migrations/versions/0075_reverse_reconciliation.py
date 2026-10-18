"""Durable bounded reverse scans and conservative generation replacement requests."""

from alembic import op

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.reverse_reconciliation_scan (
      tenant_id text NOT NULL,generation_id uuid NOT NULL,placement_bucket smallint NOT NULL,
      generation_epoch bigint NOT NULL,physical_index text NOT NULL,
      state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','scanning','idle','blocked')),
      scroll_id text CHECK(length(scroll_id)<=65536),
      lease_token uuid,lease_until timestamptz,
      attempts bigint NOT NULL DEFAULT 0,completed_cycles bigint NOT NULL DEFAULT 0,
      processed_count bigint NOT NULL DEFAULT 0,drift_count bigint NOT NULL DEFAULT 0,
      restart_count bigint NOT NULL DEFAULT 0,last_error_code text,
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),completed_at timestamptz,
      PRIMARY KEY(tenant_id,generation_id),
      FOREIGN KEY(placement_bucket,tenant_id,generation_id) REFERENCES platform.search_generation,
      CHECK((state='scanning')=(lease_token IS NOT NULL AND lease_until IS NOT NULL)),
      CHECK(state='scanning' OR (lease_token IS NULL AND lease_until IS NULL)),
      CHECK(physical_index='sp-title-v1-'||replace(generation_id::text,'-',''))
    )""")
    op.execute("""CREATE TABLE platform.reverse_reconciliation_finding (
      tenant_id text NOT NULL,generation_id uuid NOT NULL,generation_epoch bigint NOT NULL,
      document_digest text NOT NULL CHECK(document_digest ~ '^[0-9a-f]{64}$'),
      kind text NOT NULL,repair_action text NOT NULL CHECK(repair_action IN
        ('canonical_reconciliation','generation_replacement_required')),
      first_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      last_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      observations bigint NOT NULL DEFAULT 1,
      PRIMARY KEY(tenant_id,generation_id,generation_epoch,document_digest,kind),
      FOREIGN KEY(tenant_id,generation_id) REFERENCES platform.reverse_reconciliation_scan
    )""")
    op.execute("""CREATE TABLE platform.generation_repair_request (
      tenant_id text NOT NULL,generation_id uuid NOT NULL,generation_epoch bigint NOT NULL,
      state text NOT NULL DEFAULT 'replacement_required' CHECK(state IN
        ('replacement_required','replacement_bound','converged')),
      reason text NOT NULL,replacement_generation_id uuid,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,generation_id,generation_epoch),
      FOREIGN KEY(tenant_id,generation_id) REFERENCES platform.reverse_reconciliation_scan,
      CHECK((state='replacement_required')=(replacement_generation_id IS NULL))
    )""")
    for table in (
        "reverse_reconciliation_scan",
        "reverse_reconciliation_finding",
        "generation_repair_request",
    ):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_app")
        op.execute(f"GRANT SELECT,INSERT,UPDATE ON platform.{table} TO search_worker")
        op.execute(f"""CREATE POLICY worker_tenant ON platform.{table} TO search_worker
          USING(tenant_id=current_setting('app.tenant_id',true))
          WITH CHECK(tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("""CREATE INDEX reverse_reconciliation_due ON platform.reverse_reconciliation_scan
      (tenant_id,next_attempt_at,generation_id) WHERE state IN ('pending','idle')""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.reverse_reconciliation_finding)
      OR EXISTS(SELECT FROM platform.generation_repair_request) THEN
      RAISE EXCEPTION 'Retain reverse reconciliation drift and repair evidence'; END IF; END $$""")
    op.execute("DROP TABLE platform.generation_repair_request")
    op.execute("DROP TABLE platform.reverse_reconciliation_finding")
    op.execute("DROP TABLE platform.reverse_reconciliation_scan")
