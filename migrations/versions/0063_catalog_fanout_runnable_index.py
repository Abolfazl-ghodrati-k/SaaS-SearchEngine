"""Bound fanout claims by runnable work instead of completed catalog history."""

from alembic import op

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE INDEX catalog_fanout_runnable ON platform.catalog_fanout
      (tenant_id,work_id) WHERE state IN ('pending','processing')""")


def downgrade() -> None:
    op.execute("DROP INDEX platform.catalog_fanout_runnable")
