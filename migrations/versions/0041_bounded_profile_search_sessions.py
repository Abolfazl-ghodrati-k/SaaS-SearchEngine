"""Bounded source-private result sessions for compiled profile execution."""

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.search_cursor (
      placement_bucket smallint NOT NULL, tenant_id text NOT NULL, source_id text NOT NULL,
      token_hash text NOT NULL CHECK (token_hash ~ '^[0-9a-f]{64}$'),
      principal_id text NOT NULL, credential_version bigint NOT NULL CHECK (credential_version>0),
      generation_id uuid NOT NULL, generation_version bigint NOT NULL CHECK (generation_version>0),
      generation_epoch bigint NOT NULL CHECK (generation_epoch>0),
      compiled_semantic_digest text NOT NULL CHECK (compiled_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
      results jsonb NOT NULL CHECK (jsonb_typeof(results)='array' AND jsonb_array_length(results)<=1000
        AND octet_length(results::text)<=2097152),
      position integer NOT NULL CHECK (position BETWEEN 1 AND 999),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(), expires_at timestamptz NOT NULL,
      CHECK (expires_at>created_at AND expires_at<=created_at+interval '120 seconds'),
      PRIMARY KEY (tenant_id,source_id,token_hash),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.search_generation ON DELETE CASCADE,
      FOREIGN KEY (tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE
    )""")
    op.execute("CREATE INDEX search_cursor_expiry ON platform.search_cursor(expires_at)")
    op.execute("ALTER TABLE platform.search_cursor ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.search_cursor FORCE ROW LEVEL SECURITY")
    scope = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"
    op.execute(f"CREATE POLICY cursor_read ON platform.search_cursor FOR SELECT USING ({scope})")
    op.execute(
        f"CREATE POLICY cursor_insert ON platform.search_cursor FOR INSERT WITH CHECK ({scope})"
    )
    op.execute(
        f"CREATE POLICY cursor_expiry ON platform.search_cursor FOR DELETE USING ({scope} AND expires_at<=clock_timestamp())"
    )
    op.execute("REVOKE ALL ON platform.search_cursor FROM PUBLIC,search_worker")
    op.execute("GRANT SELECT,INSERT,DELETE ON platform.search_cursor TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.search_cursor WHERE expires_at>clock_timestamp())
      THEN RAISE EXCEPTION 'Wait for active search cursors before downgrade'; END IF; END $$""")
    op.execute("DROP TABLE platform.search_cursor")
