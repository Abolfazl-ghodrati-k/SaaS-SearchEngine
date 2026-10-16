"""Separate reconciliation failure budgets from lifetime claim evidence."""

from alembic import op

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.reconciliation_work ADD COLUMN
      consecutive_failures bigint NOT NULL DEFAULT 0 CHECK (consecutive_failures>=0)""")
    # Old rows cannot establish the exact consecutive streak. Preserve their
    # previous retry budget conservatively; do not reopen existing quarantines
    # or discard lifetime attempts, timestamps, errors, observations or repairs.
    op.execute("""UPDATE platform.reconciliation_work
      SET consecutive_failures=LEAST(attempts,8)
      WHERE last_failure_at IS NOT NULL
        AND state NOT IN ('healthy','repair_enqueued','superseded')""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (
      SELECT FROM platform.reconciliation_work WHERE consecutive_failures>0) THEN
      RAISE EXCEPTION 'Retain reconciliation failure-streak evidence before downgrade';
      END IF; END $$""")
    op.execute("ALTER TABLE platform.reconciliation_work DROP COLUMN consecutive_failures")
