"""Bounded internal cleanup of expired PIT ownership, without live-source access."""

from alembic import op

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE FUNCTION platform.expire_indexed_sessions(p_tenant text,p_limit integer)
      RETURNS TABLE(pit_id text) LANGUAGE plpgsql SECURITY DEFINER
      SET search_path=pg_catalog,platform AS $$ BEGIN
      IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)
        OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100 THEN
        RAISE EXCEPTION 'INVALID_INDEXED_EXPIRY_SCOPE'; END IF;
      RETURN QUERY WITH candidate AS (
        SELECT s.tenant_id,s.source_id,s.token_hash FROM platform.indexed_search_session s
        WHERE s.tenant_id=p_tenant AND s.expires_at<=clock_timestamp()
        ORDER BY s.expires_at,s.source_id,s.token_hash LIMIT p_limit FOR UPDATE SKIP LOCKED)
        DELETE FROM platform.indexed_search_session s USING candidate c
        WHERE s.tenant_id=c.tenant_id AND s.source_id=c.source_id AND s.token_hash=c.token_hash
        RETURNING s.pit_id;
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.expire_indexed_sessions(text,integer) FROM PUBLIC,search_app"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.expire_indexed_sessions(text,integer) TO search_worker"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION platform.expire_indexed_sessions(text,integer)")
