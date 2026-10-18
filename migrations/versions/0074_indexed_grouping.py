"""Replayable bounded group continuation and exact snapshot metadata."""

from alembic import op

revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE platform.indexed_search_boundary DROP CONSTRAINT indexed_search_boundary_page_check, ADD CONSTRAINT indexed_search_boundary_page_check CHECK(page BETWEEN 1 AND 100000)"
    )
    op.execute("""ALTER TABLE platform.indexed_search_session
      ADD COLUMN indexed_item_total bigint CHECK(indexed_item_total>=0),
      ADD COLUMN indexed_group_total bigint CHECK(indexed_group_total>=0
        AND indexed_group_total<=indexed_item_total),
      ADD CONSTRAINT indexed_group_metadata_pair CHECK
        ((indexed_item_total IS NULL)=(indexed_group_total IS NULL))""")
    op.execute("""CREATE TABLE platform.indexed_search_group (
      tenant_id text NOT NULL,source_id text NOT NULL,token_hash text NOT NULL,
      page integer NOT NULL CHECK(page BETWEEN 0 AND 100000),
      slot integer NOT NULL CHECK(slot BETWEEN 0 AND 99),
      group_key text NOT NULL CHECK(length(group_key) BETWEEN 1 AND 256),
      PRIMARY KEY(tenant_id,source_id,token_hash,page,slot),
      UNIQUE(tenant_id,source_id,token_hash,group_key),
      FOREIGN KEY(tenant_id,source_id,token_hash)
        REFERENCES platform.indexed_search_session ON DELETE CASCADE
    )""")
    op.execute("ALTER TABLE platform.indexed_search_group ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.indexed_search_group FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON platform.indexed_search_group FROM PUBLIC,search_worker,search_app")
    op.execute("GRANT SELECT,INSERT ON platform.indexed_search_group TO search_app")
    scope = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"
    parent = """EXISTS(SELECT FROM platform.indexed_search_session s
      WHERE s.tenant_id=indexed_search_group.tenant_id AND s.source_id=indexed_search_group.source_id
        AND s.token_hash=indexed_search_group.token_hash AND s.expires_at>clock_timestamp())"""
    op.execute(
        f"CREATE POLICY group_read ON platform.indexed_search_group FOR SELECT USING({scope} AND {parent})"
    )
    op.execute(
        f"CREATE POLICY group_insert ON platform.indexed_search_group FOR INSERT WITH CHECK({scope} AND {parent})"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.indexed_search_session
      WHERE expires_at>clock_timestamp())
      THEN RAISE EXCEPTION 'Release PIT sessions before downgrade'; END IF; END $$""")
    op.execute("DELETE FROM platform.indexed_search_session WHERE expires_at<=clock_timestamp()")
    op.execute(
        "ALTER TABLE platform.indexed_search_boundary DROP CONSTRAINT indexed_search_boundary_page_check, ADD CONSTRAINT indexed_search_boundary_page_check CHECK(page BETWEEN 1 AND 1000)"
    )
    op.execute("DROP TABLE platform.indexed_search_group")
    op.execute(
        "ALTER TABLE platform.indexed_search_session DROP CONSTRAINT indexed_group_metadata_pair, DROP COLUMN indexed_group_total, DROP COLUMN indexed_item_total"
    )
