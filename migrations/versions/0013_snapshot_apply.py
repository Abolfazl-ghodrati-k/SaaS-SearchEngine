"""Fenced, leased and resumable application of immutable READY snapshots."""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

SOURCE = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.snapshot_apply (
        placement_bucket smallint NOT NULL,tenant_id text NOT NULL,source_id text NOT NULL,
        snapshot_id text NOT NULL,scope_id text NOT NULL,authority_generation bigint NOT NULL,
        scope_epoch bigint NOT NULL,manifest_hash text NOT NULL,
        status text NOT NULL DEFAULT 'pending' CHECK
          (status IN ('pending','applying','retry_wait','applied','superseded','failed')),
        phase text NOT NULL DEFAULT 'items' CHECK (phase IN ('items','deletes','done')),
        cursor_item_id text NOT NULL DEFAULT '',batch_size integer NOT NULL DEFAULT 100
          CHECK (batch_size BETWEEN 1 AND 1000),
        created_count bigint NOT NULL DEFAULT 0,updated_count bigint NOT NULL DEFAULT 0,
        unchanged_count bigint NOT NULL DEFAULT 0,deleted_count bigint NOT NULL DEFAULT 0,
        recreated_count bigint NOT NULL DEFAULT 0,batches_completed bigint NOT NULL DEFAULT 0,
        worker_id text,lease_token uuid,lease_until timestamptz,attempts bigint NOT NULL DEFAULT 0,
        next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),last_error_code text,
        failure_reason text,requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        started_at timestamptz,updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),completed_at timestamptz,
        PRIMARY KEY (placement_bucket,tenant_id,source_id,snapshot_id),
        FOREIGN KEY (placement_bucket,tenant_id,source_id,snapshot_id) REFERENCES platform.snapshot,
        CHECK ((status='applying')=(worker_id IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL)),
        CHECK ((status IN ('applied','superseded','failed'))=(completed_at IS NOT NULL)),
        CHECK ((status='applied')=(phase='done'))
    )""")
    op.execute("""CREATE INDEX snapshot_apply_ready ON platform.snapshot_apply
      (placement_bucket,tenant_id,next_attempt_at,requested_at,snapshot_id)
      WHERE status IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX snapshot_apply_expired ON platform.snapshot_apply
      (placement_bucket,tenant_id,lease_until,snapshot_id) WHERE status='applying'""")
    op.execute("""CREATE INDEX snapshot_item_apply_scan ON platform.snapshot_item
      (placement_bucket,tenant_id,source_id,snapshot_id,item_id) INCLUDE (payload,item_hash)""")
    op.execute("""CREATE INDEX canonical_scope_apply_scan ON platform.canonical_item
      (placement_bucket,tenant_id,source_id,scope_id,item_id)
      INCLUDE (incarnation,head_revision,domain_revision,lifecycle,metadata)""")
    op.execute("ALTER TABLE platform.snapshot_apply ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.snapshot_apply FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY snapshot_apply_app ON platform.snapshot_apply TO search_app USING ({SOURCE}) WITH CHECK ({SOURCE})"
    )
    op.execute("""CREATE POLICY snapshot_apply_worker ON platform.snapshot_apply TO search_worker
      USING (tenant_id=current_setting('app.tenant_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT SELECT,INSERT ON platform.snapshot_apply TO search_app")
    op.execute("""GRANT UPDATE(status,phase,cursor_item_id,worker_id,lease_token,lease_until,
      attempts,next_attempt_at,last_error_code,failure_reason,started_at,updated_at,completed_at,
      created_count,updated_count,unchanged_count,deleted_count,recreated_count,batches_completed)
      ON platform.snapshot_apply TO search_app,search_worker""")
    op.execute(
        "GRANT SELECT ON platform.snapshot_apply,platform.snapshot,platform.snapshot_item TO search_worker"
    )
    op.execute(
        f"CREATE POLICY snapshot_worker ON platform.snapshot TO search_worker USING ({SOURCE})"
    )
    op.execute(
        f"CREATE POLICY snapshot_item_worker ON platform.snapshot_item TO search_worker USING ({SOURCE})"
    )
    op.execute(
        f"CREATE POLICY scope_apply_worker ON platform.ownership_scope TO search_worker USING ({SOURCE})"
    )
    op.execute(
        "GRANT SELECT,UPDATE(mutation_revision) ON platform.ownership_scope TO search_worker"
    )
    op.execute("GRANT EXECUTE ON FUNCTION platform.apply_canonical_item_mutation TO search_worker")
    op.execute("""GRANT INSERT(placement_bucket,tenant_id,source_id,item_id,incarnation,
      head_revision,domain_revision,lifecycle,metadata,scope_id,authority_generation,scope_epoch,created_at)
      ON platform.canonical_item TO search_worker""")
    op.execute(
        "GRANT INSERT ON platform.mutation_receipt,platform.mutation_journal TO search_worker"
    )
    op.execute("""GRANT INSERT(placement_bucket,tenant_id,source_id,work_id,receipt_id,kind,item_id,
      incarnation,target_head_revision,placement_epoch,created_at) ON platform.outbox TO search_worker""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.snapshot_apply
      WHERE status<>'pending') THEN RAISE EXCEPTION 'Retain snapshot application evidence'; END IF; END $$""")
    op.execute("DROP INDEX platform.canonical_scope_apply_scan")
    op.execute("DROP INDEX platform.snapshot_item_apply_scan")
    op.execute("DROP TABLE platform.snapshot_apply")
