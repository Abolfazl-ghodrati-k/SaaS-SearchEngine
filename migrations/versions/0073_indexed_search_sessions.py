"""Bounded source-private PIT ownership and immediate operator suppressions."""

from alembic import op

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.indexed_search_security (
      tenant_id text PRIMARY KEY REFERENCES platform.tenant ON DELETE CASCADE,
      suppressed_items text[] NOT NULL DEFAULT '{}',
      CHECK(cardinality(suppressed_items)<=1000 AND array_position(suppressed_items,NULL) IS NULL)
    )""")
    op.execute("ALTER TABLE platform.indexed_search_security ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.indexed_search_security FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY tenant_read ON platform.indexed_search_security FOR SELECT
      USING(tenant_id=current_setting('app.tenant_id',true))""")
    op.execute(
        "REVOKE ALL ON platform.indexed_search_security FROM PUBLIC,search_worker,search_app"
    )
    op.execute("GRANT SELECT ON platform.indexed_search_security TO search_app")
    op.execute("""CREATE TABLE platform.indexed_search_session (
      tenant_id text NOT NULL,source_id text NOT NULL,token_hash text NOT NULL,
      principal_id text NOT NULL,credential_version bigint NOT NULL CHECK(credential_version>0),
      generation_id uuid NOT NULL,generation_version bigint NOT NULL,generation_epoch bigint NOT NULL,
      compiled_semantic_digest text NOT NULL,request_hash text NOT NULL,security_hash text NOT NULL,
      pit_id text NOT NULL CHECK(length(pit_id) BETWEEN 1 AND 16384),
      frozen_at timestamptz NOT NULL,expires_at timestamptz NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      CHECK(expires_at>created_at AND expires_at<=created_at+interval '120 seconds'),
      CHECK(token_hash ~ '^[0-9a-f]{64}$'),
      PRIMARY KEY(tenant_id,source_id,token_hash),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE
    )""")
    op.execute("CREATE INDEX indexed_search_expiry ON platform.indexed_search_session(expires_at)")
    op.execute("""CREATE TABLE platform.indexed_search_boundary (
      tenant_id text NOT NULL,source_id text NOT NULL,token_hash text NOT NULL,
      page integer NOT NULL CHECK(page BETWEEN 1 AND 1000),
      boundary jsonb NOT NULL CHECK(jsonb_typeof(boundary)='array' AND octet_length(boundary::text)<=8192),
      PRIMARY KEY(tenant_id,source_id,token_hash,page),
      FOREIGN KEY(tenant_id,source_id,token_hash) REFERENCES platform.indexed_search_session ON DELETE CASCADE
    )""")
    scope = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"
    owner = "principal_id=current_setting('app.principal_id',true) AND credential_version=NULLIF(current_setting('app.credential_version',true),'')::bigint"
    for table in ("indexed_search_session", "indexed_search_boundary"):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_worker,search_app")
        op.execute(f"GRANT SELECT,INSERT,DELETE ON platform.{table} TO search_app")
    op.execute(
        f"CREATE POLICY owned_read ON platform.indexed_search_session FOR SELECT USING({scope} AND {owner})"
    )
    op.execute(
        f"CREATE POLICY owned_insert ON platform.indexed_search_session FOR INSERT WITH CHECK({scope} AND {owner})"
    )
    op.execute(
        f"CREATE POLICY owned_delete ON platform.indexed_search_session FOR DELETE USING({scope} AND ({owner} OR expires_at<=clock_timestamp()))"
    )
    parent = """EXISTS(SELECT FROM platform.indexed_search_session s
      WHERE s.tenant_id=indexed_search_boundary.tenant_id AND s.source_id=indexed_search_boundary.source_id
        AND s.token_hash=indexed_search_boundary.token_hash AND s.expires_at>clock_timestamp())"""
    op.execute(
        f"CREATE POLICY boundary_read ON platform.indexed_search_boundary FOR SELECT USING({scope} AND {parent})"
    )
    op.execute(
        f"CREATE POLICY boundary_insert ON platform.indexed_search_boundary FOR INSERT WITH CHECK({scope} AND {parent})"
    )

    # A narrow count function sees all credentials of this one authenticated
    # source without exposing another principal's PIT IDs or continuation data.
    op.execute("""CREATE FUNCTION platform.indexed_cursor_count() RETURNS bigint
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE tenant text:=current_setting('app.tenant_id',true);
        source text:=current_setting('app.source_id',true);
      BEGIN
      IF NOT EXISTS(SELECT FROM platform.source_registration s WHERE s.tenant_id=tenant
        AND s.source_id=source AND s.active AND s.principal_id=current_setting('app.principal_id',true)
        AND s.credential_version=NULLIF(current_setting('app.credential_version',true),'')::bigint)
      THEN RAISE EXCEPTION 'Source authorization required'; END IF;
      RETURN (SELECT count(*) FROM platform.indexed_search_session s
        WHERE s.tenant_id=tenant AND s.source_id=source AND s.expires_at>clock_timestamp())
        +(SELECT count(*) FROM platform.search_cursor s WHERE s.tenant_id=tenant
          AND s.source_id=source AND s.expires_at>clock_timestamp())
        +(SELECT count(*) FROM platform.exact_search_snapshot s WHERE s.tenant_id=tenant
          AND s.source_id=source AND s.expires_at>clock_timestamp());
      END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.indexed_cursor_count() FROM PUBLIC,search_worker")
    op.execute("GRANT EXECUTE ON FUNCTION platform.indexed_cursor_count() TO search_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS platform.indexed_cursor_count()")
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.indexed_search_session WHERE expires_at>clock_timestamp())
      THEN RAISE EXCEPTION 'Release indexed PIT sessions before downgrade'; END IF; END $$""")
    op.execute("DROP TABLE platform.indexed_search_boundary")
    op.execute("DROP TABLE platform.indexed_search_session")
    op.execute("DROP TABLE platform.indexed_search_security")
