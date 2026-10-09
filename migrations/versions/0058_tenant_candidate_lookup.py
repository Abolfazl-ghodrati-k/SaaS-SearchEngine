"""Tenant/item lookup for bounded canonical proofs across source-owned scopes."""

from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The partition primary key starts with placement_bucket; the source-oriented
    # covering index scans a tenant's source range for item-only proof requests.
    # This nonunique index preserves all authority constraints and forced RLS.
    op.execute(
        "CREATE INDEX canonical_item_tenant_item ON platform.canonical_item(tenant_id,item_id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX platform.canonical_item_tenant_item")
