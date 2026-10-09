"""Source priority/mode registrations cannot reinterpret existing canonical history."""

from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE FUNCTION platform.guard_catalog_ordering() RETURNS trigger LANGUAGE plpgsql
      SET search_path=pg_catalog,platform AS $$ BEGIN
      IF TG_OP='UPDATE' AND NEW IS NOT DISTINCT FROM OLD THEN RETURN NEW; END IF;
      IF EXISTS(SELECT FROM platform.canonical_item WHERE tenant_id=NEW.tenant_id AND source_id=NEW.source_id)
        OR EXISTS(SELECT FROM platform.catalog_identity WHERE tenant_id=NEW.tenant_id AND source_id=NEW.source_id AND entity_type=NEW.entity_type)
      THEN RAISE EXCEPTION 'Source ordering must be registered before canonical history'; END IF;
      RETURN NEW; END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.guard_catalog_ordering FROM PUBLIC,search_app,search_worker"
    )
    op.execute(
        "CREATE TRIGGER immutable_catalog_ordering BEFORE INSERT OR UPDATE ON platform.catalog_ordering FOR EACH ROW EXECUTE FUNCTION platform.guard_catalog_ordering()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER immutable_catalog_ordering ON platform.catalog_ordering")
    op.execute("DROP FUNCTION platform.guard_catalog_ordering")
