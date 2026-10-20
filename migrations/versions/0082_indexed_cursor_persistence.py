"""Consolidate source-private cursor mutations without changing privileges or RLS."""

from alembic import op

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # VOLATILE is required: after waiting for the transaction lock, quota reads
    # must see commits that completed during the wait (READ COMMITTED).
    # This function neither authenticates nor owns the transaction. Its caller
    # establishes authenticated SET LOCAL context first and commits afterwards.
    op.execute("""CREATE FUNCTION platform.persist_indexed_cursor(
      p_token text,p_page integer,p_boundary jsonb,p_groups jsonb,p_session jsonb,p_limit integer)
      RETURNS text LANGUAGE plpgsql VOLATILE SECURITY INVOKER
      SET search_path=pg_catalog,pg_temp AS $$
      DECLARE
        tenant text:=current_setting('app.tenant_id',true);
        source text:=current_setting('app.source_id',true);
        inserted integer;
        actual jsonb;
      BEGIN
        IF p_session IS NOT NULL THEN
          PERFORM pg_advisory_xact_lock(hashtextextended('indexed-search:'||tenant||':'||source,0));
          DELETE FROM platform.indexed_search_session WHERE expires_at<=clock_timestamp();
          IF platform.indexed_cursor_count()>=p_limit THEN RETURN 'limit'; END IF;
          INSERT INTO platform.indexed_search_session
            (tenant_id,source_id,token_hash,principal_id,credential_version,
             generation_id,generation_version,generation_epoch,compiled_semantic_digest,
             request_hash,security_hash,pit_id,frozen_at,expires_at,indexed_item_total,indexed_group_total)
          VALUES(tenant,source,p_token,current_setting('app.principal_id',true),
            NULLIF(current_setting('app.credential_version',true),'')::bigint,
            (p_session->>'generation')::uuid,(p_session->>'version')::bigint,
            (p_session->>'epoch')::bigint,p_session->>'digest',p_session->>'request',
            p_session->>'security',p_session->>'pit',(p_session->>'now')::timestamptz,
            (p_session->>'expiry')::timestamptz,(p_session->>'item_total')::bigint,
            (p_session->>'group_total')::bigint);
        END IF;
        IF p_groups IS NOT NULL THEN
          INSERT INTO platform.indexed_search_group(tenant_id,source_id,token_hash,page,slot,group_key)
            SELECT tenant,source,p_token,p_page,(ordinality-1)::integer,value
            FROM jsonb_array_elements_text(p_groups) WITH ORDINALITY
            ON CONFLICT DO NOTHING;
          SELECT jsonb_agg(group_key ORDER BY slot) INTO actual
            FROM platform.indexed_search_group WHERE token_hash=p_token AND page=p_page;
          IF actual IS DISTINCT FROM p_groups THEN RETURN 'group_conflict'; END IF;
        END IF;
        INSERT INTO platform.indexed_search_boundary(tenant_id,source_id,token_hash,page,boundary)
          VALUES(tenant,source,p_token,p_page+1,p_boundary) ON CONFLICT DO NOTHING;
        GET DIAGNOSTICS inserted=ROW_COUNT;
        IF inserted=0 THEN
          SELECT boundary INTO actual FROM platform.indexed_search_boundary
            WHERE token_hash=p_token AND page=p_page+1;
          IF actual IS DISTINCT FROM p_boundary THEN RETURN 'boundary_conflict'; END IF;
        END IF;
        RETURN 'ok';
      END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.persist_indexed_cursor FROM PUBLIC,search_worker")
    op.execute("GRANT EXECUTE ON FUNCTION platform.persist_indexed_cursor TO search_app")


def downgrade() -> None:
    # No table, stored session, boundary, expiry or grant is changed by upgrade.
    op.execute(
        "DROP FUNCTION platform.persist_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer)"
    )
