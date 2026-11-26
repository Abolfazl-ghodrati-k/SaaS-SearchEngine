"""Limit free alias comparisons across every serving process for a tenant."""

from alembic import op

revision = "0093"
down_revision = "0092"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.alias_preview_quota (
      tenant_id text PRIMARY KEY REFERENCES platform.tenant ON DELETE CASCADE,
      window_start timestamptz NOT NULL,
      comparisons integer NOT NULL CHECK(comparisons BETWEEN 1 AND 20))""")
    op.execute("ALTER TABLE platform.alias_preview_quota ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.alias_preview_quota FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON platform.alias_preview_quota FROM PUBLIC,search_app,search_worker")
    op.execute("""CREATE FUNCTION platform.acquire_alias_preview() RETURNS boolean
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE t text:=current_setting('app.tenant_id',true);
        s text:=current_setting('app.source_id',true);
        p text:=current_setting('app.principal_id',true);
        v text:=current_setting('app.credential_version',true);
        n timestamptz:=clock_timestamp(); accepted text;
      BEGIN
        IF NOT EXISTS(SELECT FROM platform.source_registration r
          WHERE r.tenant_id=t AND r.source_id=s AND r.active AND r.principal_id=p
          AND r.credential_version::text=v) THEN RETURN false; END IF;
        INSERT INTO platform.alias_preview_quota AS q(tenant_id,window_start,comparisons)
          VALUES(t,n,1)
          ON CONFLICT(tenant_id) DO UPDATE SET
            window_start=CASE WHEN q.window_start<=n-interval '1 hour'
              THEN n ELSE q.window_start END,
            comparisons=CASE WHEN q.window_start<=n-interval '1 hour'
              THEN 1 ELSE q.comparisons+1 END
          WHERE q.window_start<=n-interval '1 hour' OR q.comparisons<20
          RETURNING tenant_id INTO accepted;
        RETURN accepted IS NOT NULL;
      END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.acquire_alias_preview() FROM PUBLIC,search_worker")
    op.execute("GRANT EXECUTE ON FUNCTION platform.acquire_alias_preview() TO search_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION platform.acquire_alias_preview()")
    op.execute("DROP TABLE platform.alias_preview_quota")
