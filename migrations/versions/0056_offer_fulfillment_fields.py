"""Explicit commercial coverage and fulfillment fields, preserving existing offers."""

from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None

COLUMNS = {
    "discount_bps": "integer NOT NULL DEFAULT 0 CHECK(discount_bps BETWEEN 0 AND 10000)",
    "delivery_minutes": "integer CHECK(delivery_minutes BETWEEN 0 AND 525600)",
    "payment_methods": "text[] NOT NULL DEFAULT '{}'",
    "delivery_methods": "text[] NOT NULL DEFAULT '{}'",
    "service_area_ids": "text[] NOT NULL DEFAULT '{}'",
    "commercial_valid_from": "timestamptz",
    "commercial_verified_until": "timestamptz",
}


def upgrade() -> None:
    for name, definition in COLUMNS.items():
        op.execute(f"ALTER TABLE platform.catalog_offer ADD COLUMN {name} {definition}")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.catalog_offer WHERE discount_bps<>0 OR delivery_minutes IS NOT NULL
      OR cardinality(payment_methods)>0 OR cardinality(delivery_methods)>0 OR cardinality(service_area_ids)>0
      OR commercial_valid_from IS NOT NULL OR commercial_verified_until IS NOT NULL)
      OR EXISTS(SELECT FROM platform.lexical_registry_compilation WHERE compiled_artifact#>>'{index_contract,schema_version}'='catalog-index-v2')
      THEN RAISE EXCEPTION 'Retain offer fulfillment history'; END IF; END $$""")
    for name in COLUMNS:
        op.execute(f"ALTER TABLE platform.catalog_offer DROP COLUMN {name}")
