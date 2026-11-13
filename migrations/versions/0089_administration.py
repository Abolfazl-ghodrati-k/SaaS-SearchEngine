"""Separate administrator identities, sessions and audited cross-tenant operations."""

from pathlib import Path

from alembic import op

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None


def upgrade() -> None:
    root = Path(__file__).parent
    for name in ("schema", "auth", "reads", "writes"):
        op.execute((root / f"0089_admin_{name}.sql").read_text())


def downgrade() -> None:
    raise RuntimeError("Administrator audit history must be retained; restore an approved backup.")
