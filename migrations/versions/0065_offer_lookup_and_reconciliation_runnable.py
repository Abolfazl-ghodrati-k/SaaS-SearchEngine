"""Bound offer lookup and skip terminal reconciliation history when claiming."""

from alembic import op

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE INDEX catalog_offer_item_incarnation ON platform.catalog_offer
      (tenant_id,(item->>'id'),(item->>'incarnation'),entity_id COLLATE "C")""")
    op.execute("""CREATE INDEX reconciliation_runnable ON platform.reconciliation_work
      (tenant_id,next_attempt_at,item_id,work_id)
      WHERE state IN ('pending','retry_wait','waiting','processing')""")


def downgrade() -> None:
    op.execute("DROP INDEX platform.reconciliation_runnable")
    op.execute("DROP INDEX platform.catalog_offer_item_incarnation")
