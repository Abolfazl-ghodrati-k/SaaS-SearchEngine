"""Independent source-owned item scopes within one tenant."""

from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE platform.ownership_scope DROP CONSTRAINT ownership_scope_tenant_id_entity_type_domain_key"
    )
    op.execute(
        "ALTER TABLE platform.ownership_scope ADD CONSTRAINT ownership_scope_source_domain_key UNIQUE(tenant_id,source_id,entity_type,domain)"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.ownership_scope GROUP BY tenant_id,entity_type,domain HAVING count(*)>1)
      THEN RAISE EXCEPTION 'Retain independent source scope history'; END IF; END $$""")
    op.execute(
        "ALTER TABLE platform.ownership_scope DROP CONSTRAINT ownership_scope_source_domain_key"
    )
    op.execute(
        "ALTER TABLE platform.ownership_scope ADD CONSTRAINT ownership_scope_tenant_id_entity_type_domain_key UNIQUE(tenant_id,entity_type,domain)"
    )
