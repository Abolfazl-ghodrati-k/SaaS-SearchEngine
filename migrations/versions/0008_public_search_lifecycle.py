"""Allow the frozen index lifecycle values used by public search."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE platform.canonical_item DROP CONSTRAINT canonical_item_lifecycle_check")
    op.execute("""ALTER TABLE platform.canonical_item ADD CONSTRAINT canonical_item_lifecycle_check
        CHECK (lifecycle IN ('active','unpublished','tombstoned'))""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS
        (SELECT FROM platform.canonical_item WHERE lifecycle<>'unpublished') THEN
        RAISE EXCEPTION 'Reconcile active or tombstoned items before downgrade'; END IF; END $$""")
    op.execute("ALTER TABLE platform.canonical_item DROP CONSTRAINT canonical_item_lifecycle_check")
    op.execute("""ALTER TABLE platform.canonical_item ADD CONSTRAINT canonical_item_lifecycle_check
        CHECK (lifecycle='unpublished')""")
