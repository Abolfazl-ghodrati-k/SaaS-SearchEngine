"""Explicit source-supplied brand spellings, separate from reviewed search policy."""

from alembic import op

revision = "0095"
down_revision = "0094"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE FUNCTION platform.valid_catalog_brand_aliases(values_ text[])
      RETURNS boolean LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
      SELECT cardinality(values_)<=16
        AND COALESCE(array_ndims(values_),1)=1
        AND NOT EXISTS(SELECT FROM unnest(values_) AS value
          WHERE value IS NULL OR length(value) NOT BETWEEN 1 AND 128
          OR value ~ '[[:cntrl:]]') $$""")
    op.execute("""REVOKE ALL ON FUNCTION platform.valid_catalog_brand_aliases(text[])
      FROM PUBLIC,search_app,search_worker""")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.valid_catalog_brand_aliases(text[]) TO search_app"
    )
    op.execute("""ALTER TABLE platform.catalog_brand
      ADD COLUMN aliases text[] NOT NULL DEFAULT '{}',
      ADD CONSTRAINT catalog_brand_aliases_valid
        CHECK(platform.valid_catalog_brand_aliases(aliases))""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.catalog_brand
      WHERE cardinality(aliases)>0)
      THEN RAISE EXCEPTION 'Remove explicit brand aliases before downgrade'; END IF; END $$""")
    op.execute("ALTER TABLE platform.catalog_brand DROP COLUMN aliases")
    op.execute("DROP FUNCTION platform.valid_catalog_brand_aliases(text[])")
