"""Request admission capabilities and bounded generation pins for indexed journeys."""

from alembic import op
from sqlalchemy import text

revision = "0084"
down_revision = "0083"
branch_labels = None
depends_on = None


def _definition(signature: str) -> str:
    return str(
        op.get_bind()
        .execute(
            text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
            {"signature": "platform." + signature},
        )
        .scalar_one()
    )


def upgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.search_request_lease WHERE expires_at>clock_timestamp())
        OR EXISTS(SELECT FROM platform.indexed_search_session s
          LEFT JOIN platform.search_generation g USING(tenant_id,generation_id)
          WHERE s.expires_at>clock_timestamp() AND
            (g.state IS NULL OR g.state NOT IN ('active','retained'))) THEN
        RAISE EXCEPTION 'Drain requests and unavailable indexed sessions before upgrade';
      END IF;
      END $$""")
    # This private column is never writable/readable by application roles.
    # Existing canonical budget functions and their authority checks stay intact.
    op.execute("""ALTER TABLE platform.search_request_lease ADD COLUMN generation_id uuid,
      ADD COLUMN indexed_request boolean NOT NULL DEFAULT false,
      ADD COLUMN indexed_operation jsonb CHECK (indexed_operation IS NULL OR
        (jsonb_typeof(indexed_operation)='object' AND octet_length(indexed_operation::text)<=1048576))""")
    op.execute("""CREATE INDEX indexed_request_generation_pin ON platform.search_request_lease
      (tenant_id,generation_id,expires_at) WHERE generation_id IS NOT NULL""")
    op.execute("""CREATE INDEX indexed_session_generation_pin ON platform.indexed_search_session
      (tenant_id,generation_id,expires_at)""")

    # Copy the installed, reviewed admission algorithm. Only indexed admission
    # uses the already authenticated transaction; canonical callers keep the old
    # function including its mutable source check. Explicit column names avoid
    # coupling the old INSERT ... VALUES contract to the new nullable column.
    original = _definition("acquire_search_budget()")
    op.execute(
        original.replace(
            "INSERT INTO platform.search_request_lease VALUES",
            "INSERT INTO platform.search_request_lease "
            "(token,tenant_id,source_id,principal_id,credential_version,expires_at) VALUES",
        )
    )
    admitted = original.replace(
        "acquire_search_budget()", "acquire_indexed_budget(p_generation uuid,p_operation jsonb)"
    )
    check = """        IF NOT EXISTS(SELECT FROM platform.source_registration r
          WHERE r.tenant_id=t AND r.source_id=s AND r.active AND r.principal_id=p
          AND r.credential_version::text=v) THEN RETURN NULL; END IF;"""
    if check not in admitted:
        raise RuntimeError("Unexpected budget authority definition")
    admitted = admitted.replace(
        check,
        """
        IF NULLIF(t,'') IS NULL OR NULLIF(s,'') IS NULL OR NULLIF(p,'') IS NULL
          OR NULLIF(v,'') IS NULL THEN RAISE EXCEPTION 'Admitted context required'; END IF;
        IF jsonb_typeof(p_operation) IS DISTINCT FROM 'object'
          OR COALESCE(p_operation->>'kind','') NOT IN ('lexical','profile')
          OR COALESCE(length(p_operation->>'binding'),0) NOT BETWEEN 32 AND 128
          OR jsonb_typeof(p_operation->'suppressed') IS DISTINCT FROM 'array'
          THEN RAISE EXCEPTION 'Invalid indexed operation'; END IF;
        IF p_operation->>'kind'='profile' THEN
          IF p_generation IS NULL OR NOT (p_operation ?& ARRAY['token','page','request','security',
              'digest','version','epoch','pit','now','expiry','size','grouped','limit'])
            OR (p_operation->>'token') !~ '^[0-9a-f]{64}$'
            OR (p_operation->>'page')::integer NOT BETWEEN 0 AND 100000
            OR (p_operation->>'size')::integer NOT BETWEEN 1 AND 100
            OR (p_operation->>'limit')::integer NOT BETWEEN 1 AND 128
            OR jsonb_typeof(p_operation->'grouped') IS DISTINCT FROM 'boolean'
            THEN RAISE EXCEPTION 'Invalid indexed cursor operation'; END IF;
        END IF;
        IF p_generation IS NOT NULL THEN
          -- Same tenant fence as activation/rollback/retirement/cleanup.
          -- This transaction ends before any engine I/O.
          PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:'||t,0));
          PERFORM 1 FROM platform.search_generation WHERE tenant_id=t
            AND generation_id=p_generation AND state IN ('active','retained') FOR UPDATE;
          IF NOT FOUND THEN RETURN NULL; END IF;
        END IF;""",
    )
    admitted = admitted.replace(
        "INSERT INTO platform.search_request_lease VALUES(result,t,s,p,v::bigint,n+interval '300 seconds');",
        """INSERT INTO platform.search_request_lease
          (token,tenant_id,source_id,principal_id,credential_version,expires_at,generation_id,indexed_request,indexed_operation)
          VALUES(result,t,s,p,v::bigint,n+interval '300 seconds',p_generation,true,p_operation);""",
    )
    op.execute(admitted)

    op.execute("""CREATE FUNCTION platform.resume_indexed_request(p_lease uuid) RETURNS boolean
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE admitted platform.search_request_lease;
      BEGIN
        SELECT * INTO admitted FROM platform.search_request_lease
          WHERE token=p_lease AND indexed_request AND expires_at>clock_timestamp();
        IF NOT FOUND THEN RETURN false; END IF;
        -- Ownership comes exclusively from this unguessable accepted capability,
        -- never from HTTP fields or a previous connection's GUCs.
        PERFORM set_config('app.tenant_id',admitted.tenant_id,true),
          set_config('app.source_id',admitted.source_id,true),
          set_config('app.principal_id',admitted.principal_id,true),
          set_config('app.credential_version',admitted.credential_version::text,true);
        RETURN true;
      END $$""")
    op.execute("""CREATE FUNCTION platform.admitted_indexed_cursor_count(p_lease uuid) RETURNS bigint
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE tenant text:=current_setting('app.tenant_id',true);
        source text:=current_setting('app.source_id',true);
      BEGIN
        IF NOT EXISTS(SELECT FROM platform.search_request_lease WHERE token=p_lease
          AND indexed_request AND generation_id IS NOT NULL AND expires_at>clock_timestamp()
          AND tenant_id=tenant AND source_id=source
          AND principal_id=current_setting('app.principal_id',true)
          AND credential_version::text=current_setting('app.credential_version',true))
          THEN RAISE EXCEPTION 'Admitted indexed capability required'; END IF;
        RETURN (SELECT count(*) FROM platform.indexed_search_session
          WHERE tenant_id=tenant AND source_id=source AND expires_at>clock_timestamp())
          +(SELECT count(*) FROM platform.search_cursor
          WHERE tenant_id=tenant AND source_id=source AND expires_at>clock_timestamp())
          +(SELECT count(*) FROM platform.exact_search_snapshot
          WHERE tenant_id=tenant AND source_id=source AND expires_at>clock_timestamp());
      END $$""")
    persistence = _definition("persist_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer)")
    persistence = persistence.replace(
        "platform.persist_indexed_cursor(", "platform.persist_admitted_indexed_cursor("
    )
    persistence = persistence.replace("p_limit integer)", "p_limit integer, p_lease uuid)")
    persistence = persistence.replace(
        "platform.indexed_cursor_count()", "platform.admitted_indexed_cursor_count(p_lease)"
    )
    op.execute(persistence)
    op.execute("""CREATE FUNCTION platform.begin_indexed_finalization(p_lease uuid,p_binding text)
      RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE admitted platform.search_request_lease;
      BEGIN
        SELECT * INTO admitted FROM platform.search_request_lease WHERE token=p_lease
          AND indexed_request AND expires_at>clock_timestamp()
          AND indexed_operation->>'binding'=p_binding FOR UPDATE;
        IF NOT FOUND THEN RETURN NULL; END IF;
        PERFORM set_config('app.tenant_id',admitted.tenant_id,true),
          set_config('app.source_id',admitted.source_id,true),
          set_config('app.principal_id',admitted.principal_id,true),
          set_config('app.credential_version',admitted.credential_version::text,true);
        RETURN admitted.indexed_operation || jsonb_build_object('generation',admitted.generation_id);
      END $$""")
    op.execute("""CREATE FUNCTION platform.finalize_indexed_request(
      p_lease uuid,p_binding text,p_result jsonb) RETURNS text
      LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
      DECLARE operation jsonb; actual text[]; expected text[];
        saved platform.indexed_search_session; session_data jsonb; status text;
        page_number integer; has_more boolean;
      BEGIN
        -- Sequential statements: restore the capability's owner before any RLS
        -- read/write. No mutable authentication or active generation lookup.
        operation:=platform.begin_indexed_finalization(p_lease,p_binding);
        IF operation IS NULL THEN RETURN 'capability_invalid'; END IF;
        SELECT suppressed_items INTO actual FROM platform.indexed_search_security
          WHERE tenant_id=current_setting('app.tenant_id',true);
        actual:=COALESCE(actual,ARRAY[]::text[]);
        expected:=ARRAY(SELECT jsonb_array_elements_text(operation->'suppressed'));
        IF NOT (actual @> expected AND expected @> actual) THEN RETURN 'stale'; END IF;
        IF operation->>'kind'='lexical' THEN
          IF p_result IS NOT NULL THEN RETURN 'operation_invalid'; END IF;
        ELSIF operation->>'kind'='profile' THEN
          IF (operation->>'expiry')::timestamptz<=clock_timestamp() THEN RETURN 'expired'; END IF;
          IF jsonb_typeof(p_result) IS DISTINCT FROM 'object'
            OR NOT (p_result ?& ARRAY['pit','more','boundary','groups','item_total','group_total','facets'])
            OR p_result-ARRAY['pit','more','boundary','groups','item_total','group_total','facets']<>'{}'::jsonb
            OR jsonb_typeof(p_result->'more') IS DISTINCT FROM 'boolean'
            OR jsonb_typeof(p_result->'pit') IS DISTINCT FROM 'string'
            OR length(p_result->>'pit') NOT BETWEEN 1 AND 16384 THEN RETURN 'operation_invalid'; END IF;
          page_number:=(operation->>'page')::integer;
          has_more:=(p_result->>'more')::boolean;
          IF has_more THEN
            IF page_number>=100000 OR jsonb_typeof(p_result->'boundary') IS DISTINCT FROM 'array'
              OR octet_length((p_result->'boundary')::text)>8192 THEN RETURN 'operation_invalid'; END IF;
            IF (operation->>'grouped')::boolean THEN
              IF jsonb_typeof(p_result->'groups') IS DISTINCT FROM 'array' THEN RETURN 'operation_invalid'; END IF;
              IF jsonb_array_length(p_result->'groups')<>(operation->>'size')::integer THEN RETURN 'operation_invalid'; END IF;
            ELSIF p_result->'groups'<>'null'::jsonb THEN RETURN 'operation_invalid'; END IF;
          ELSIF p_result->'boundary'<>'null'::jsonb OR p_result->'groups'<>'null'::jsonb
            OR p_result->'facets'<>'null'::jsonb THEN RETURN 'operation_invalid'; END IF;
          IF page_number>0 THEN
            SELECT * INTO saved FROM platform.indexed_search_session
              WHERE token_hash=operation->>'token';
            IF NOT FOUND THEN RETURN 'cursor_invalid'; END IF;
            IF saved.expires_at<=clock_timestamp() THEN RETURN 'expired'; END IF;
            IF ROW(saved.generation_id::text,saved.compiled_semantic_digest,saved.request_hash,
                   saved.security_hash,saved.pit_id,saved.frozen_at,saved.expires_at)
               IS DISTINCT FROM ROW(operation->>'generation',operation->>'digest',operation->>'request',
                   operation->>'security',operation->>'pit',(operation->>'now')::timestamptz,
                   (operation->>'expiry')::timestamptz)
              OR p_result->>'pit' IS DISTINCT FROM saved.pit_id
              OR p_result->'facets'<>'null'::jsonb
              OR NOT EXISTS(SELECT FROM platform.indexed_search_boundary
                WHERE token_hash=saved.token_hash AND page=page_number) THEN RETURN 'cursor_invalid'; END IF;
            IF (operation->>'grouped')::boolean AND
              ROW(saved.indexed_item_total,saved.indexed_group_total) IS DISTINCT FROM
              ROW((p_result->>'item_total')::bigint,(p_result->>'group_total')::bigint)
              THEN RETURN 'operation_invalid'; END IF;
          ELSE
            -- Only engine-derived result fields enter this immutable template;
            -- caller-supplied owner, token, page or generation are never used.
            session_data:=jsonb_build_object(
              'generation',operation->>'generation','version',operation->'version',
              'epoch',operation->'epoch','digest',operation->>'digest',
              'request',operation->>'request','security',operation->>'security',
              'now',operation->>'now','expiry',operation->>'expiry',
              'pit',p_result->>'pit','item_total',p_result->'item_total',
              'group_total',p_result->'group_total','facets',p_result->'facets');
          END IF;
        ELSE RETURN 'operation_invalid'; END IF;
        BEGIN
          IF operation->>'kind'='profile' AND has_more THEN
            status:=platform.persist_admitted_indexed_cursor(
              operation->>'token',page_number,p_result->'boundary',NULLIF(p_result->'groups','null'::jsonb),
              session_data,(operation->>'limit')::integer,p_lease);
            IF status<>'ok' THEN RAISE EXCEPTION USING ERRCODE='P0401',MESSAGE=status; END IF;
          END IF;
          PERFORM platform.release_search_budget(p_lease);
        EXCEPTION WHEN SQLSTATE 'P0401' THEN
          -- A non-ok replay/quota result cannot leave partial cursor writes,
          -- even if a SQL caller commits without interpreting this status.
          RETURN SQLERRM;
        END;
        RETURN 'ok';
      END $$""")

    for function in (
        "acquire_indexed_budget(uuid,jsonb)",
        "begin_indexed_finalization(uuid,text)",
        "finalize_indexed_request(uuid,text,jsonb)",
        "resume_indexed_request(uuid)",
        "admitted_indexed_cursor_count(uuid)",
        "persist_admitted_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer,uuid)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION platform.{function} FROM PUBLIC,search_worker")
        op.execute(f"GRANT EXECUTE ON FUNCTION platform.{function} TO search_app")

    # Retirement is the only route to managed physical cleanup. Reject it while
    # either committed requests or sessions exist. Row update locking serializes
    # this check with admission; lease-to-session transfer commits atomically.
    # SECURITY DEFINER sees pins from all sources without exposing their data.
    op.execute("""CREATE FUNCTION platform.guard_indexed_generation_pins() RETURNS trigger
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$ BEGIN
      IF (TG_OP='DELETE' OR NEW.state IN ('retired','abandoned')) AND (
        EXISTS(SELECT FROM platform.search_request_lease WHERE tenant_id=OLD.tenant_id
          AND generation_id=OLD.generation_id AND expires_at>clock_timestamp()) OR
        EXISTS(SELECT FROM platform.indexed_search_session WHERE tenant_id=OLD.tenant_id
          AND generation_id=OLD.generation_id AND expires_at>clock_timestamp())) THEN
        RAISE EXCEPTION 'GENERATION_SEARCH_PINNED' USING ERRCODE='23514';
      END IF;
      IF TG_OP='DELETE' THEN RETURN OLD; END IF;
      RETURN NEW;
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.guard_indexed_generation_pins() FROM PUBLIC,search_app,search_worker"
    )
    op.execute("""CREATE TRIGGER guard_indexed_generation_pins BEFORE UPDATE OF state OR DELETE
      ON platform.search_generation FOR EACH ROW
      EXECUTE FUNCTION platform.guard_indexed_generation_pins()""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.search_request_lease WHERE indexed_request
        AND expires_at>clock_timestamp()) OR EXISTS(SELECT FROM platform.indexed_search_session
        WHERE expires_at>clock_timestamp()) THEN
        RAISE EXCEPTION 'Drain indexed requests and sessions before downgrade';
      END IF;
      END $$""")
    op.execute("DROP TRIGGER guard_indexed_generation_pins ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_indexed_generation_pins()")
    op.execute("DROP FUNCTION platform.finalize_indexed_request(uuid,text,jsonb)")
    op.execute("DROP FUNCTION platform.begin_indexed_finalization(uuid,text)")
    op.execute(
        "DROP FUNCTION platform.persist_admitted_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer,uuid)"
    )
    op.execute("DROP FUNCTION platform.admitted_indexed_cursor_count(uuid)")
    op.execute("DROP FUNCTION platform.resume_indexed_request(uuid)")
    op.execute("DROP FUNCTION platform.acquire_indexed_budget(uuid,jsonb)")
    op.execute("DROP INDEX platform.indexed_session_generation_pin")
    op.execute("""ALTER TABLE platform.search_request_lease DROP COLUMN generation_id,
      DROP COLUMN indexed_request, DROP COLUMN indexed_operation""")
    original = _definition("acquire_search_budget()")
    op.execute(
        original.replace(
            "INSERT INTO platform.search_request_lease (token,tenant_id,source_id,principal_id,credential_version,expires_at) VALUES",
            "INSERT INTO platform.search_request_lease VALUES",
        )
    )
