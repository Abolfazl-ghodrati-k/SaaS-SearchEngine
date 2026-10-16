"""Index projection FIFO claims and canonical offer lookups without bypassing RLS."""

from alembic import op

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE INDEX outbox_runnable_order ON platform.outbox
      (placement_bucket,tenant_id,created_at,work_id)
      WHERE state IN ('pending','retry_wait','processing')""")
    # JSON extraction cannot generally precede a forced RLS security barrier.
    # Same-row generated values let ordinary text equality use an index while
    # preserving the existing policies and canonical JSON as the sole input.
    op.execute("""ALTER TABLE platform.catalog_offer
      ADD COLUMN item_id_lookup text GENERATED ALWAYS AS (item->>'id') STORED,
      ADD COLUMN item_incarnation_lookup text GENERATED ALWAYS AS (item->>'incarnation') STORED""")
    op.execute("""CREATE INDEX catalog_offer_canonical_item ON platform.catalog_offer
      (tenant_id,item_id_lookup,item_incarnation_lookup,entity_id COLLATE "C")""")


def downgrade() -> None:
    op.execute("DROP INDEX platform.catalog_offer_canonical_item")
    op.execute("""ALTER TABLE platform.catalog_offer
      DROP COLUMN item_incarnation_lookup, DROP COLUMN item_id_lookup""")
    op.execute("DROP INDEX platform.outbox_runnable_order")
