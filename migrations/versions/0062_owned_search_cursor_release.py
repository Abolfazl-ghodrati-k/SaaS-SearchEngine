"""Allow an authenticated owner to explicitly release one signed cursor session."""

from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Preserve forced RLS and all existing grants. Early deletion additionally
    # requires the exact decoded token, source principal and credential version.
    op.execute("""CREATE POLICY cursor_owner_release ON platform.search_cursor
      FOR DELETE TO search_app USING (
        tenant_id=current_setting('app.tenant_id',true)
        AND source_id=current_setting('app.source_id',true)
        AND principal_id=current_setting('app.principal_id',true)
        AND credential_version=NULLIF(current_setting('app.credential_version',true),'')::bigint
        AND token_hash=current_setting('app.release_cursor_hash',true)
      )""")


def downgrade() -> None:
    op.execute("DROP POLICY cursor_owner_release ON platform.search_cursor")
