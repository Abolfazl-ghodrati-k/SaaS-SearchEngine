"""Operator-owned global/source admission for compact query snapshots."""

from alembic import op

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.exact_snapshot_policy (
      singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
      global_bytes bigint NOT NULL DEFAULT 2147483648 CHECK(global_bytes BETWEEN 2097152 AND 17179869184),
      global_cursors integer NOT NULL DEFAULT 256 CHECK(global_cursors BETWEEN 1 AND 4096),
      global_builds integer NOT NULL DEFAULT 16 CHECK(global_builds BETWEEN 1 AND 256))""")
    op.execute("INSERT INTO platform.exact_snapshot_policy(singleton) VALUES(true)")
    op.execute("ALTER TABLE platform.exact_snapshot_policy ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.exact_snapshot_policy FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON platform.exact_snapshot_policy FROM PUBLIC,search_app,search_worker")
    op.execute("""CREATE FUNCTION platform.reserve_exact_snapshot(p_token text,p_cursors integer,
      p_builds integer,p_bytes bigint,p_source_bytes bigint,p_seconds integer) RETURNS boolean
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE t text:=current_setting('app.tenant_id',true);s text:=current_setting('app.source_id',true);
        p text:=current_setting('app.principal_id',true);v text:=current_setting('app.credential_version',true);
        policy platform.exact_snapshot_policy;n timestamptz;legacy bigint;
      BEGIN
        IF p_token IS NULL OR p_token !~ '^[0-9a-f]{64}$' OR p_cursors IS NULL OR p_builds IS NULL
          OR p_bytes IS NULL OR p_source_bytes IS NULL OR p_seconds IS NULL
          OR p_cursors NOT BETWEEN 1 AND 128 OR p_builds NOT BETWEEN 1 AND 16
          OR p_bytes NOT BETWEEN 2097152 AND 268435456 OR p_source_bytes NOT BETWEEN 2097152 AND 1073741824
          OR p_seconds NOT BETWEEN 1 AND 120 OR NOT EXISTS(SELECT FROM platform.source_registration r
            WHERE r.tenant_id=t AND r.source_id=s AND r.active AND r.principal_id=p AND r.credential_version::text=v)
          THEN RETURN false; END IF;
        SELECT * INTO STRICT policy FROM platform.exact_snapshot_policy WHERE singleton FOR UPDATE;
        PERFORM pg_advisory_xact_lock(hashtextextended('search-cursor:'||t||':'||s,0));
        n:=clock_timestamp();
        -- Bounded global reclamation prevents abandoned sources retaining disk
        -- indefinitely. Counting unreclaimed expired reservations is conservative.
        DELETE FROM platform.exact_search_snapshot WHERE (tenant_id,source_id,token_hash) IN (
          SELECT tenant_id,source_id,token_hash FROM platform.exact_search_snapshot
          WHERE expires_at<=n ORDER BY expires_at LIMIT 1 FOR UPDATE SKIP LOCKED);
        DELETE FROM platform.search_cursor WHERE tenant_id=t AND source_id=s AND expires_at<=n;
        SELECT count(*) INTO legacy FROM platform.search_cursor WHERE tenant_id=t AND source_id=s;
        IF (SELECT count(*) FROM platform.exact_search_snapshot)>=policy.global_cursors
          OR (SELECT count(*) FROM platform.exact_search_snapshot WHERE NOT ready)>=policy.global_builds
          OR (SELECT coalesce(sum(reserved_bytes),0) FROM platform.exact_search_snapshot)+p_bytes>policy.global_bytes
          OR (SELECT count(*) FROM platform.exact_search_snapshot WHERE tenant_id=t AND source_id=s)+legacy>=p_cursors
          OR (SELECT count(*) FROM platform.exact_search_snapshot WHERE tenant_id=t AND source_id=s AND NOT ready)>=p_builds
          OR (SELECT coalesce(sum(reserved_bytes),0) FROM platform.exact_search_snapshot WHERE tenant_id=t AND source_id=s)+legacy*2097152+p_bytes>p_source_bytes
          THEN RETURN false; END IF;
        INSERT INTO platform.exact_search_snapshot
          (tenant_id,source_id,token_hash,principal_id,credential_version,reserved_bytes,created_at,expires_at)
          VALUES(t,s,p_token,p,v::bigint,p_bytes,n,n+make_interval(secs=>p_seconds));
        RETURN true;
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.reserve_exact_snapshot(text,integer,integer,bigint,bigint,integer) FROM PUBLIC,search_worker"
    )
    op.execute("REVOKE INSERT ON platform.exact_search_snapshot FROM search_app")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.reserve_exact_snapshot(text,integer,integer,bigint,bigint,integer) TO search_app"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.exact_search_snapshot)
      OR EXISTS(SELECT FROM platform.exact_snapshot_policy WHERE (global_bytes,global_cursors,global_builds)!=(2147483648,256,16))
      THEN RAISE EXCEPTION 'Retain active snapshots or operator snapshot policy'; END IF; END $$""")
    op.execute(
        "DROP FUNCTION platform.reserve_exact_snapshot(text,integer,integer,bigint,bigint,integer)"
    )
    op.execute("DROP TABLE platform.exact_snapshot_policy")
    op.execute("GRANT INSERT ON platform.exact_search_snapshot TO search_app")
