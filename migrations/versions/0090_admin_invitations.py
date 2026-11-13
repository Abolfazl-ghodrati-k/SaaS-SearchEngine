"""Invited administrator password setup and database-enforced access levels."""

from pathlib import Path

from alembic import op

revision = "0090"
down_revision = "0089"
branch_labels = None
depends_on = None


def upgrade() -> None:
    root = Path(__file__).parent
    for name in ("roles", "invitations", "management"):
        op.execute((root / f"0090_admin_{name}.sql").read_text())
    for name, permission in [("read", "read"), ("write", "write")]:
        # Preserve the reviewed operation bodies; strengthen their DB authorization boundary.
        definition = (
            op.get_bind()
            .exec_driver_sql(
                f"SELECT pg_get_functiondef('platform.admin_{name}(uuid,text,text,jsonb)'::regprocedure)"
            )
            .scalar_one()
        )
        expression = (
            "'read'"
            if permission == "read"
            else "CASE action WHEN 'logout' THEN 'read' WHEN 'adjust_wallet' THEN 'wallet_write' ELSE 'users_write' END"
        )
        op.execute(
            definition.replace(
                "PERFORM platform.admin_require(a,h);",
                f"PERFORM platform.admin_authorize(a,h,{expression});",
            )
        )


def downgrade() -> None:
    raise RuntimeError("Administrator access and invitation history must be retained.")
