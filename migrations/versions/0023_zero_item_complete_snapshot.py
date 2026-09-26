"""Permit the zero-chunk representation of a complete empty snapshot."""

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE platform.snapshot DROP CONSTRAINT snapshot_expected_chunk_count_check")
    op.execute(
        "ALTER TABLE platform.snapshot "
        "ADD CONSTRAINT snapshot_expected_chunk_count_check "
        "CHECK (expected_chunk_count BETWEEN 0 AND 1000)"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF EXISTS (
            SELECT FROM platform.snapshot WHERE expected_chunk_count=0
        ) THEN
            RAISE EXCEPTION 'Remove zero-chunk snapshot evidence before downgrade';
        END IF;
    END $$""")
    op.execute("ALTER TABLE platform.snapshot DROP CONSTRAINT snapshot_expected_chunk_count_check")
    op.execute(
        "ALTER TABLE platform.snapshot "
        "ADD CONSTRAINT snapshot_expected_chunk_count_check "
        "CHECK (expected_chunk_count BETWEEN 1 AND 1000)"
    )
