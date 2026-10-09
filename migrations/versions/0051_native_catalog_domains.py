"""Independent native catalog version floors and immutable source ordering."""

from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.native_catalog_version (
      tenant_id text NOT NULL,source_id text NOT NULL,entity_type text NOT NULL,entity_id text NOT NULL,
      domain text NOT NULL CHECK(domain IN ('metadata','lifecycle')),
      authority_generation bigint NOT NULL,scope_epoch bigint NOT NULL,source_version bigint NOT NULL CHECK(source_version>=0),
      PRIMARY KEY(tenant_id,source_id,entity_type,entity_id,domain),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE)""")
    op.execute("""INSERT INTO platform.native_catalog_version
      SELECT tenant_id,source_id,entity_type,entity_id,'metadata',authority_generation,scope_epoch,native_version
      FROM platform.catalog_identity WHERE native_version IS NOT NULL""")
    op.execute("ALTER TABLE platform.native_catalog_version ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.native_catalog_version FORCE ROW LEVEL SECURITY")
    scope = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"
    op.execute(
        f"CREATE POLICY owned ON platform.native_catalog_version TO search_app USING({scope}) WITH CHECK({scope})"
    )
    op.execute("REVOKE ALL ON platform.native_catalog_version FROM PUBLIC,search_worker")
    op.execute("GRANT SELECT,INSERT,UPDATE ON platform.native_catalog_version TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.native_catalog_version)
      THEN RAISE EXCEPTION 'Retain native catalog domain floors'; END IF; END $$""")
    op.execute("DROP TABLE platform.native_catalog_version")
