"""Preserve historical snapshot receipt origins with explicit worker columns."""

from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT INSERT(receipt_id) ON platform.outbox TO search_worker")


def downgrade() -> None:
    # This grant was present before catalog support and must survive downgrade.
    pass
