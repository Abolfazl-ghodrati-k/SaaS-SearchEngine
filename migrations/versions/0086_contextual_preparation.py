"""Sequential invoker request preparation and single capability completion."""

from alembic import op
from sqlalchemy import text

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None

PREPARE = """CREATE FUNCTION platform.prepare_contextual_request(
  t text,s text,p text,v bigint,token text,page_number integer,continuation boolean,hit_page boolean,group_limit integer)
  RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY INVOKER
  SET search_path=pg_catalog,pg_temp AS $$
  DECLARE saved platform.indexed_search_session; state jsonb; control jsonb; history jsonb;
    bytes bigint; entries bigint; facets jsonb; facet_bytes bigint;
  BEGIN
    IF NOT platform.authenticate_source_context(t,s,p,v) THEN
      RETURN jsonb_build_object('valid',false); END IF;
    IF page_number NOT BETWEEN 0 AND 100000 OR group_limit NOT BETWEEN 1 AND 33554432 THEN
      RAISE EXCEPTION 'Invalid preparation bounds'; END IF;
    IF continuation THEN
      SELECT * INTO saved FROM platform.indexed_search_session
        WHERE token_hash=token AND search_contract='contextual-facets-v1';
      IF NOT FOUND THEN RETURN jsonb_build_object('valid',true,'session',null); END IF;
      -- Preserve expiry precedence before any history allocation/budget check.
      IF saved.expires_at<=clock_timestamp() THEN
        RETURN jsonb_build_object('valid',true,'session',jsonb_build_object('live',false));
      END IF;
      SELECT COALESCE(jsonb_agg(jsonb_build_object('facet',facet_id,'page',page,'payload',payload)),'[]'::jsonb),
        COALESCE(sum(octet_length(payload::text)+octet_length(facet_id)+32),0) INTO facets,facet_bytes
        FROM platform.indexed_facet_boundary WHERE token_hash=token;
      state:=to_jsonb(saved)||jsonb_build_object('live',saved.expires_at>clock_timestamp(),
        'boundary',(SELECT boundary FROM platform.indexed_search_boundary WHERE token_hash=token AND page=page_number),
        'facet_boundaries',facets,'facet_bytes',facet_bytes);
      IF hit_page AND saved.contextual_request->>'grouping'='canonical_group' THEN
      SELECT count(*),COALESCE(sum(octet_length(group_key)+8),0) INTO entries,bytes
        FROM platform.indexed_search_group WHERE token_hash=token AND page<page_number;
      IF entries>100000 OR bytes>group_limit THEN
        RETURN jsonb_build_object('valid',true,'group_limit',true); END IF;
      SELECT COALESCE(jsonb_agg(group_key ORDER BY page,slot),'[]'::jsonb) INTO history
        FROM platform.indexed_search_group WHERE token_hash=token AND page<page_number;
      END IF;
    END IF;
    SELECT jsonb_build_object('generation',CASE WHEN g.generation_id IS NULL THEN NULL ELSE
      to_jsonb(g)||jsonb_build_object('plan_row',to_jsonb(gp),'compilation_row',to_jsonb(c),
        'registry_row',to_jsonb(r),'policy_row',to_jsonb(cp)) END,
      'suppressed',COALESCE(security.suppressed_items,ARRAY[]::text[]),
      'now',clock_timestamp(),'admitted',policy.admitted) INTO control
    FROM (SELECT 1) anchor
    LEFT JOIN platform.search_generation g ON g.tenant_id=t AND
      ((NOT continuation AND g.state='active') OR (continuation AND g.generation_id=saved.generation_id))
    LEFT JOIN platform.indexed_search_security security ON security.tenant_id=t
    LEFT JOIN platform.source_search_policy policy ON policy.tenant_id=t AND policy.source_id=s
    LEFT JOIN platform.generation_plan gp ON gp.tenant_id=g.tenant_id AND gp.plan_id=g.generation_plan_id
    LEFT JOIN platform.lexical_registry_compilation c ON c.tenant_id=g.tenant_id AND c.compilation_id=g.compilation_id
    LEFT JOIN platform.lexical_registry_revision r ON r.tenant_id=c.tenant_id AND r.registry_id=c.registry_id
      AND r.revision=c.registry_revision AND r.semantic_digest=c.registry_semantic_digest
    LEFT JOIN platform.contextual_facet_policy_head ch ON ch.tenant_id=g.tenant_id AND ch.compilation_id=g.compilation_id
    LEFT JOIN platform.contextual_facet_policy_revision cp ON cp.tenant_id=g.tenant_id AND cp.compilation_id=g.compilation_id
      AND cp.revision=COALESCE(saved.contextual_policy_revision,ch.revision);
    RETURN control||jsonb_build_object('valid',true,'session',state,'groups',COALESCE(history,'[]'::jsonb));
  END $$"""


def upgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.search_request_lease
      WHERE indexed_request AND expires_at>clock_timestamp()) THEN
      RAISE EXCEPTION 'Drain indexed requests before preparation upgrade'; END IF; END $$""")
    op.execute("CREATE TABLE platform.preparation_previous_function(definition text NOT NULL)")
    op.execute(
        "REVOKE ALL ON platform.preparation_previous_function FROM PUBLIC,search_app,search_worker"
    )
    connection = op.get_bind()
    original = connection.execute(
        text(
            "SELECT pg_get_functiondef('platform.finalize_indexed_request(uuid,text,jsonb)'::regprocedure)"
        )
    ).scalar_one()
    inner = connection.execute(
        text(
            "SELECT pg_get_functiondef('platform.finalize_contextual_request(uuid,jsonb,jsonb)'::regprocedure)"
        )
    ).scalar_one()
    connection.execute(
        text("INSERT INTO platform.preparation_previous_function VALUES(:source)"),
        {"source": original},
    )
    # Inline the invoker body after the outer capability has restored its owner.
    # The separately callable helper keeps its own capability validation.
    block = inner[inner.index("DECLARE saved") : inner.rindex("END")]
    block = block.replace(
        "DECLARE saved", "DECLARE o jsonb:=operation; r jsonb:=p_result; saved", 1
    )
    start = block.index("    -- A direct call")
    end = block.index("    SELECT suppressed_items", start)
    block = block[:start] + block[end:]
    # Parent lock already serializes publication. Read committed rows before
    # attempting INSERT, so a matching replay performs no speculative writes.
    group_insert = """INSERT INTO platform.indexed_search_group(tenant_id,source_id,token_hash,page,slot,group_key)
              SELECT tenant,source,o->>'token',logical_page,(ordinality-1)::integer,value FROM jsonb_array_elements_text(r->'groups') WITH ORDINALITY ON CONFLICT DO NOTHING;
            SELECT jsonb_agg(g.group_key ORDER BY g.slot) INTO actual FROM platform.indexed_search_group g WHERE g.token_hash=o->>'token' AND g.page=logical_page;"""
    assert group_insert in block
    block = block.replace(
        group_insert,
        """SELECT jsonb_agg(g.group_key ORDER BY g.slot) INTO actual FROM platform.indexed_search_group g WHERE g.token_hash=o->>'token' AND g.page=logical_page;
            IF actual IS NULL THEN
              INSERT INTO platform.indexed_search_group(tenant_id,source_id,token_hash,page,slot,group_key)
                SELECT tenant,source,o->>'token',logical_page,(ordinality-1)::integer,value FROM jsonb_array_elements_text(r->'groups') WITH ORDINALITY;
              actual:=r->'groups';
            END IF;""",
    )
    boundary_insert = """INSERT INTO platform.indexed_search_boundary(tenant_id,source_id,token_hash,page,boundary)
            VALUES(tenant,source,o->>'token',logical_page+1,r->'boundary') ON CONFLICT DO NOTHING;
          SELECT h.boundary INTO actual FROM platform.indexed_search_boundary h WHERE h.token_hash=o->>'token' AND h.page=logical_page+1;"""
    assert boundary_insert in block
    block = block.replace(
        boundary_insert,
        """SELECT h.boundary INTO actual FROM platform.indexed_search_boundary h WHERE h.token_hash=o->>'token' AND h.page=logical_page+1;
          IF NOT FOUND THEN
            INSERT INTO platform.indexed_search_boundary(tenant_id,source_id,token_hash,page,boundary)
              VALUES(tenant,source,o->>'token',logical_page+1,r->'boundary');
            actual:=r->'boundary';
          END IF;""",
    )
    branch = "IF operation->>'kind' LIKE 'contextual_%' THEN\n" + block + "END;\nEND IF;\n"
    anchor = "IF operation IS NULL THEN RETURN 'capability_invalid'; END IF;"
    assert original.count(anchor) == 1
    updated = original.replace(anchor, anchor + "\n" + branch)
    op.execute(updated)
    op.execute(PREPARE)
    op.execute(
        "REVOKE ALL ON FUNCTION platform.prepare_contextual_request(text,text,text,bigint,text,integer,boolean,boolean,integer) FROM PUBLIC,search_worker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.prepare_contextual_request(text,text,text,bigint,text,integer,boolean,boolean,integer) TO search_app"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.search_request_lease
      WHERE indexed_request AND expires_at>clock_timestamp()) THEN
      RAISE EXCEPTION 'Drain indexed requests before preparation downgrade'; END IF; END $$""")
    original = (
        op.get_bind()
        .execute(text("SELECT definition FROM platform.preparation_previous_function"))
        .scalar_one()
    )
    op.execute(original)
    op.execute(
        "DROP FUNCTION platform.prepare_contextual_request(text,text,text,bigint,text,integer,boolean,boolean,integer)"
    )
    op.execute("DROP TABLE platform.preparation_previous_function")
