"""Durable fenced validation of one caught-up concrete generation."""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

TENANT = "tenant_id=current_setting('app.tenant_id',true)"


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.generation_validation (
      placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,
      generation_epoch bigint NOT NULL,schema_version text NOT NULL,physical_index text NOT NULL,
      placement_epoch bigint NOT NULL,requested_by_source_id text NOT NULL,
      validation_boundary jsonb NOT NULL CHECK (jsonb_typeof(validation_boundary)='array'),
      status text NOT NULL DEFAULT 'pending' CHECK (status IN
        ('pending','validating','retry_wait','validated','stale','superseded','failed')),
      phase text NOT NULL DEFAULT 'preflight' CHECK (phase IN
        ('preflight','reconcile','aggregate','query_checks','performance','finalize','done')),
      cursor_item_id text NOT NULL DEFAULT '',batch_size integer NOT NULL DEFAULT 100
        CHECK (batch_size BETWEEN 1 AND 1000),
      expected_documents bigint NOT NULL DEFAULT 0,verified_documents bigint NOT NULL DEFAULT 0,
      expected_active bigint NOT NULL DEFAULT 0,expected_unpublished bigint NOT NULL DEFAULT 0,
      expected_tombstoned bigint NOT NULL DEFAULT 0,
      missing_documents bigint NOT NULL DEFAULT 0,stale_revision_count bigint NOT NULL DEFAULT 0,
      hash_mismatch_count bigint NOT NULL DEFAULT 0,lifecycle_mismatch_count bigint NOT NULL DEFAULT 0,
      tenant_mismatch_count bigint NOT NULL DEFAULT 0,unexpected_documents bigint NOT NULL DEFAULT 0,
      query_checks_passed bigint NOT NULL DEFAULT 0,query_checks_failed bigint NOT NULL DEFAULT 0,
      visibility_retry_count integer NOT NULL DEFAULT 0 CHECK (visibility_retry_count>=0),
      max_batch_latency_ms double precision NOT NULL DEFAULT 0 CHECK (max_batch_latency_ms>=0),
      max_query_latency_ms double precision NOT NULL DEFAULT 0 CHECK (max_query_latency_ms>=0),
      failure_samples jsonb NOT NULL DEFAULT '[]'::jsonb CHECK
        (jsonb_typeof(failure_samples)='array' AND jsonb_array_length(failure_samples)<=10),
      worker_id text,lease_token uuid,lease_until timestamptz,attempts bigint NOT NULL DEFAULT 0,
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),last_error_code text,
      requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),started_at timestamptz,
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),completed_at timestamptz,
      PRIMARY KEY (placement_bucket,tenant_id,generation_id),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.generation_catchup ON DELETE RESTRICT,
      CHECK ((status='validating')=(worker_id IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL)),
      CHECK ((status IN ('validated','stale','superseded','failed'))=(completed_at IS NOT NULL))
    )""")
    op.execute("""CREATE INDEX generation_validation_due ON platform.generation_validation
      (tenant_id,next_attempt_at,requested_at,generation_id)
      WHERE status IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX generation_validation_expired ON platform.generation_validation
      (tenant_id,lease_until,generation_id) WHERE status='validating'""")
    op.execute("ALTER TABLE platform.generation_validation ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_validation FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY generation_validation_app ON platform.generation_validation
      TO search_app USING (tenant_id=current_setting('app.tenant_id',true)
        AND requested_by_source_id=current_setting('app.source_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true)
        AND requested_by_source_id=current_setting('app.source_id',true))""")
    op.execute(
        f"CREATE POLICY generation_validation_worker ON platform.generation_validation "
        f"TO search_worker USING ({TENANT}) WITH CHECK ({TENANT})"
    )
    op.execute("GRANT SELECT,INSERT ON platform.generation_validation TO search_app")
    op.execute("GRANT SELECT ON platform.generation_validation TO search_worker")
    op.execute("""GRANT UPDATE(status,phase,validation_boundary,generation_epoch,schema_version,
      physical_index,placement_epoch,cursor_item_id,expected_documents,verified_documents,
      expected_active,expected_unpublished,expected_tombstoned,missing_documents,
      stale_revision_count,hash_mismatch_count,lifecycle_mismatch_count,tenant_mismatch_count,
      unexpected_documents,query_checks_passed,query_checks_failed,visibility_retry_count,
      max_batch_latency_ms,max_query_latency_ms,failure_samples,worker_id,lease_token,lease_until,
      attempts,next_attempt_at,last_error_code,started_at,updated_at,completed_at)
      ON platform.generation_validation TO search_worker""")
    op.execute("""GRANT UPDATE(status,phase,validation_boundary,generation_epoch,schema_version,
      physical_index,placement_epoch,cursor_item_id,expected_documents,verified_documents,
      expected_active,expected_unpublished,expected_tombstoned,missing_documents,
      stale_revision_count,hash_mismatch_count,lifecycle_mismatch_count,tenant_mismatch_count,
      unexpected_documents,query_checks_passed,query_checks_failed,visibility_retry_count,
      max_batch_latency_ms,max_query_latency_ms,failure_samples,next_attempt_at,last_error_code,
      updated_at,completed_at) ON platform.generation_validation TO search_app""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.generation_validation) THEN
      RAISE EXCEPTION 'Retain generation validation evidence'; END IF; END $$""")
    op.execute("DROP TABLE platform.generation_validation")
