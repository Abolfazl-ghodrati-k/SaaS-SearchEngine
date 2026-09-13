"""Tenant placement foundation; canonical workflow DDL belongs to P1.1."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA platform")
    op.execute("GRANT USAGE ON SCHEMA platform TO search_app")
    op.execute("""
        CREATE TABLE platform.tenant (
            tenant_id text PRIMARY KEY CHECK (length(tenant_id) BETWEEN 1 AND 128),
            placement_bucket smallint NOT NULL CHECK (placement_bucket BETWEEN 0 AND 255),
            placement_id text NOT NULL DEFAULT 'local-primary',
            placement_epoch bigint NOT NULL DEFAULT 1 CHECK (placement_epoch > 0),
            UNIQUE (tenant_id, placement_bucket)
        )
    """)
    op.execute("ALTER TABLE platform.tenant ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.tenant FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY tenant_scope ON platform.tenant
        USING (tenant_id = current_setting('app.tenant_id', true))
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true))""")
    op.execute("GRANT SELECT ON platform.tenant TO search_app")
    op.execute("GRANT SELECT ON alembic_version TO search_app")


def downgrade() -> None:
    op.execute("DROP TABLE platform.tenant")
    op.execute("DROP SCHEMA platform")
