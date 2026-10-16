"""Operator-bounded configurable lifetime for complete large-result traversal."""

from alembic import op

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None


def reservation_sql(maximum: int, operator_limit: bool) -> str:
    policy_check = (
        "IF p_seconds>policy.max_cursor_seconds THEN RETURN false; END IF;"
        if operator_limit
        else ""
    )
    return f"""CREATE OR REPLACE FUNCTION platform.reserve_exact_snapshot(p_token text,p_cursors integer,
      p_builds integer,p_bytes bigint,p_source_bytes bigint,p_seconds integer) RETURNS boolean
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE t text:=current_setting('app.tenant_id',true);s text:=current_setting('app.source_id',true);
        p text:=current_setting('app.principal_id',true);v text:=current_setting('app.credential_version',true);
        policy platform.exact_snapshot_policy;n timestamptz;legacy bigint;
      BEGIN
        IF p_token IS NULL OR p_token !~ '^[0-9a-f]{{64}}$' OR p_cursors IS NULL OR p_builds IS NULL
          OR p_bytes IS NULL OR p_source_bytes IS NULL OR p_seconds IS NULL
          OR p_cursors NOT BETWEEN 1 AND 128 OR p_builds NOT BETWEEN 1 AND 16
          OR p_bytes NOT BETWEEN 2097152 AND 268435456 OR p_source_bytes NOT BETWEEN 2097152 AND 1073741824
          OR p_seconds NOT BETWEEN 1 AND {maximum} OR NOT EXISTS(SELECT FROM platform.source_registration r
            WHERE r.tenant_id=t AND r.source_id=s AND r.active AND r.principal_id=p AND r.credential_version::text=v)
          THEN RETURN false; END IF;
        SELECT * INTO STRICT policy FROM platform.exact_snapshot_policy WHERE singleton FOR UPDATE;
        {policy_check}
        PERFORM pg_advisory_xact_lock(hashtextextended('search-cursor:'||t||':'||s,0));
        n:=clock_timestamp();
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
      END $$"""


def upgrade() -> None:
    # 0066's unnamed lifetime constraint is identified by its actual columns,
    # avoiding dependence on PostgreSQL's generated constraint name.
    op.execute("""DO $$ DECLARE name text; BEGIN
      SELECT conname INTO STRICT name FROM pg_constraint
        WHERE conrelid='platform.exact_search_snapshot'::regclass AND contype='c'
          AND pg_get_constraintdef(oid) LIKE '%expires_at%';
      EXECUTE format('ALTER TABLE platform.exact_search_snapshot DROP CONSTRAINT %I',name);
      END $$""")
    op.execute("""ALTER TABLE platform.exact_search_snapshot ADD CONSTRAINT exact_snapshot_lifetime_bound
      CHECK(expires_at>created_at AND expires_at<=created_at+interval '3600 seconds')""")
    op.execute("""ALTER TABLE platform.exact_snapshot_policy ADD COLUMN max_cursor_seconds integer
      NOT NULL DEFAULT 3600 CHECK(max_cursor_seconds BETWEEN 1 AND 3600)""")
    op.execute(reservation_sql(3600, True))


def downgrade() -> None:
    # Never shorten a live issued cursor or discard an operator's tighter bound.
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.exact_search_snapshot
          WHERE expires_at>clock_timestamp() AND expires_at>created_at+interval '120 seconds')
        OR EXISTS(SELECT FROM platform.exact_snapshot_policy WHERE max_cursor_seconds<>3600)
      THEN RAISE EXCEPTION 'Retain live long-lived snapshots or operator lifetime policy'; END IF;
      END $$""")
    op.execute("""DELETE FROM platform.exact_search_snapshot
      WHERE expires_at<=clock_timestamp() AND expires_at>created_at+interval '120 seconds'""")
    op.execute(
        "ALTER TABLE platform.exact_search_snapshot DROP CONSTRAINT exact_snapshot_lifetime_bound"
    )
    op.execute("""ALTER TABLE platform.exact_search_snapshot ADD
      CHECK(expires_at>created_at AND expires_at<=created_at+interval '120 seconds')""")
    op.execute(reservation_sql(120, False))
    op.execute("ALTER TABLE platform.exact_snapshot_policy DROP COLUMN max_cursor_seconds")
