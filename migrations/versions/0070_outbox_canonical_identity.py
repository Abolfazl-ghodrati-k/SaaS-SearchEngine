"""Bound reconciliation recovery to one canonical item's durable intents."""

from alembic import op

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE INDEX outbox_canonical_identity ON platform.outbox
      (placement_bucket,tenant_id,item_id,incarnation,target_head_revision)""")


def downgrade() -> None:
    op.execute("DROP INDEX platform.outbox_canonical_identity")
