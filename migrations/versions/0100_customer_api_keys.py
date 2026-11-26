"""Individually revocable, tenant-bound integration credentials."""

from pathlib import Path

from alembic import op

revision = "0100"
down_revision = "0097"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().info.get("legacy_customer_revision") in ("0091", "0092"):
        return
    op.execute(Path(__file__).with_suffix(".sql").read_text())


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.customer_api_key)
      THEN RAISE EXCEPTION 'Preserve integration key history before downgrade'; END IF; END $$""")
    op.execute("DROP FUNCTION platform.api_key_authenticate(uuid,text)")
    op.execute("DROP FUNCTION platform.api_key_create(uuid,text,text,text,text[],integer)")
    op.execute("DROP FUNCTION platform.api_key_revoke(uuid)")
    op.execute("DROP TABLE platform.customer_api_key")
