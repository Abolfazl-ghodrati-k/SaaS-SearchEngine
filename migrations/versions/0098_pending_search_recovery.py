"""Index the pending billed searches inspected under a wallet lock."""

from alembic import op

revision = "0098"
down_revision = "0097"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE INDEX billed_search_pending_expiry
        ON platform.billed_search (tenant_id, expires_at)
        WHERE state = 'pending'""")


def downgrade() -> None:
    op.execute("DROP INDEX platform.billed_search_pending_expiry")
