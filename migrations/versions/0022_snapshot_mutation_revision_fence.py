"""Bind snapshots to mutation revision and fence bounded application."""

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""UPDATE platform.snapshot_apply SET status='superseded',
        failure_reason='missing_observation_fence',completed_at=clock_timestamp(),
        updated_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL
        WHERE status IN ('pending','applying','retry_wait')""")
    op.execute("ALTER TABLE platform.snapshot ADD COLUMN expected_mutation_revision bigint")
    # An old snapshot has no trustworthy observation revision. Zero is deliberately
    # conservative: it can apply only when the scope has never accepted a mutation.
    op.execute(
        "UPDATE platform.snapshot SET expected_mutation_revision=0 "
        "WHERE expected_mutation_revision IS NULL"
    )
    op.execute("ALTER TABLE platform.snapshot ALTER COLUMN expected_mutation_revision SET NOT NULL")
    op.execute(
        "ALTER TABLE platform.snapshot ADD CONSTRAINT snapshot_expected_mutation_revision "
        "CHECK (expected_mutation_revision>=0)"
    )
    op.execute(
        "ALTER TABLE platform.snapshot_apply "
        "ADD COLUMN expected_mutation_revision bigint NOT NULL DEFAULT 0, "
        "ADD COLUMN current_mutation_revision bigint NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE platform.snapshot_apply "
        "ALTER COLUMN expected_mutation_revision DROP DEFAULT, "
        "ALTER COLUMN current_mutation_revision DROP DEFAULT"
    )
    op.execute(
        "ALTER TABLE platform.snapshot_apply "
        "ADD CONSTRAINT snapshot_apply_expected_mutation_revision "
        "CHECK (expected_mutation_revision>=0), "
        "ADD CONSTRAINT snapshot_apply_current_mutation_revision "
        "CHECK (current_mutation_revision>=expected_mutation_revision)"
    )
    op.execute("GRANT UPDATE(scope_epoch) ON platform.ownership_scope TO search_worker")
    op.execute("GRANT UPDATE(scope_epoch) ON platform.canonical_item TO search_worker")
    op.execute(
        "GRANT UPDATE(current_mutation_revision) ON platform.snapshot_apply TO search_worker"
    )
    op.execute("""CREATE INDEX snapshot_apply_scope_fence
        ON platform.snapshot_apply (tenant_id,source_id,scope_id)
        WHERE status IN ('pending','applying','retry_wait')""")


def downgrade() -> None:
    op.execute("DROP INDEX platform.snapshot_apply_scope_fence")
    op.execute(
        "REVOKE UPDATE(current_mutation_revision) ON platform.snapshot_apply FROM search_worker"
    )
    op.execute("REVOKE UPDATE(scope_epoch) ON platform.canonical_item FROM search_worker")
    op.execute("REVOKE UPDATE(scope_epoch) ON platform.ownership_scope FROM search_worker")
    op.execute(
        "ALTER TABLE platform.snapshot_apply DROP COLUMN current_mutation_revision, "
        "DROP COLUMN expected_mutation_revision"
    )
    op.execute("ALTER TABLE platform.snapshot DROP COLUMN expected_mutation_revision")
