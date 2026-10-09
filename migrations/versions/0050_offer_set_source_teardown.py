"""Offer-set floors survive ordinary deletes without blocking source teardown."""

from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE OR REPLACE FUNCTION platform.catalog_offer_set_changed() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog,platform AS $$ BEGIN
        IF TG_OP IN ('UPDATE','DELETE') AND EXISTS(SELECT FROM platform.source_registration
          WHERE tenant_id=OLD.tenant_id AND source_id=OLD.source_id) THEN
          INSERT INTO platform.catalog_offer_set(tenant_id,source_id,item_id,revision)
          VALUES(OLD.tenant_id,OLD.source_id,OLD.item->>'id',1)
          ON CONFLICT(tenant_id,item_id) DO UPDATE SET revision=platform.catalog_offer_set.revision+1;
        END IF;
        IF TG_OP IN ('INSERT','UPDATE') AND EXISTS(SELECT FROM platform.source_registration
          WHERE tenant_id=NEW.tenant_id AND source_id=NEW.source_id) THEN
          INSERT INTO platform.catalog_offer_set(tenant_id,source_id,item_id,revision)
          VALUES(NEW.tenant_id,NEW.source_id,NEW.item->>'id',1)
          ON CONFLICT(tenant_id,item_id) DO UPDATE SET revision=platform.catalog_offer_set.revision+1;
        END IF; RETURN NULL; END $$""")


def downgrade() -> None:
    # Preserve this safe trigger on downgrade; 0045 owns its eventual removal.
    pass
