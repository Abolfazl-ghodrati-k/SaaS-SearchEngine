"""Indexes for bounded snapshot-apply operational diagnostics."""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The partial index excludes completed history from the actionable backlog scan.
    op.execute("""CREATE INDEX snapshot_apply_source_actionable ON platform.snapshot_apply
      (placement_bucket,tenant_id,source_id,next_attempt_at,requested_at,snapshot_id)
      WHERE status IN ('pending','retry_wait')""")
    # This supports the source-scoped state aggregates without reading job payloads.
    op.execute("""CREATE INDEX snapshot_apply_source_status ON platform.snapshot_apply
      (placement_bucket,tenant_id,source_id,status)""")
    # The diagnostic response returns at most ten terminal events, newest first.
    op.execute("""CREATE INDEX snapshot_apply_source_terminal_recent ON platform.snapshot_apply
      (placement_bucket,tenant_id,source_id,completed_at DESC,snapshot_id)
      WHERE status IN ('failed','superseded')""")


def downgrade() -> None:
    op.execute("DROP INDEX platform.snapshot_apply_source_terminal_recent")
    op.execute("DROP INDEX platform.snapshot_apply_source_status")
    op.execute("DROP INDEX platform.snapshot_apply_source_actionable")
