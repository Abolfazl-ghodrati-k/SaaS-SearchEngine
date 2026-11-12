"""Immutable contextual policy and bounded owner-private facet journeys."""

from alembic import op
from sqlalchemy import text

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None


def definition(name: str) -> str:
    return str(
        op.get_bind()
        .execute(
            text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"),
            {"name": "platform." + name},
        )
        .scalar_one()
    )


def upgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.search_request_lease
      WHERE indexed_request AND expires_at>clock_timestamp()) THEN
      RAISE EXCEPTION 'Drain indexed requests before contextual upgrade'; END IF; END $$""")
    # Exact installed 0084 definitions are retained privately for history-safe rollback.
    op.execute(
        "CREATE TABLE platform.contextual_previous_function(signature text PRIMARY KEY, definition text NOT NULL)"
    )
    op.execute(
        "REVOKE ALL ON platform.contextual_previous_function FROM PUBLIC,search_app,search_worker"
    )
    signatures = (
        "acquire_indexed_budget(uuid,jsonb)",
        "finalize_indexed_request(uuid,text,jsonb)",
        "persist_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer)",
        "persist_admitted_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer,uuid)",
    )
    originals = {s: definition(s) for s in signatures}
    for signature, source in originals.items():
        op.get_bind().execute(
            text("INSERT INTO platform.contextual_previous_function VALUES(:signature,:source)"),
            {"signature": signature, "source": source},
        )
    op.execute("""CREATE TABLE platform.contextual_facet_policy_revision(
      tenant_id text NOT NULL,compilation_id text NOT NULL,revision bigint NOT NULL CHECK(revision>0),
      compiled_semantic_digest text NOT NULL CHECK(compiled_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      schema_version text NOT NULL CHECK(schema_version='1.0'),compiler_version text NOT NULL CHECK(compiler_version='1.0'),
      bundle jsonb NOT NULL CHECK(jsonb_typeof(bundle)='object' AND octet_length(bundle::text)<=262144),
      policy_digest text NOT NULL CHECK(policy_digest ~ '^sha256:[0-9a-f]{64}$'),
      publication_id text NOT NULL,expected_head_revision bigint,principal_id text NOT NULL,source_id text NOT NULL,
      request_id text NOT NULL,published_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,compilation_id,revision),UNIQUE(tenant_id,compilation_id,revision,policy_digest),
      UNIQUE(tenant_id,compilation_id,publication_id),
      FOREIGN KEY(tenant_id,compilation_id) REFERENCES platform.lexical_registry_compilation,
      CHECK(bundle->'normalized'->>'compilation_id'=compilation_id AND
        bundle->'normalized'->>'compiled_semantic_digest'=compiled_semantic_digest AND
        (bundle->'normalized'->>'revision')::bigint=revision))""")
    op.execute("""CREATE TABLE platform.contextual_facet_policy_head(
      tenant_id text NOT NULL,compilation_id text NOT NULL,revision bigint NOT NULL,policy_digest text NOT NULL,
      PRIMARY KEY(tenant_id,compilation_id),FOREIGN KEY(tenant_id,compilation_id,revision,policy_digest)
      REFERENCES platform.contextual_facet_policy_revision(tenant_id,compilation_id,revision,policy_digest))""")
    for table in ("contextual_facet_policy_revision", "contextual_facet_policy_head"):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_worker,search_app")
        op.execute(f"GRANT SELECT,INSERT ON platform.{table} TO search_app")
        op.execute(f"""CREATE POLICY tenant ON platform.{table} TO search_app
          USING(tenant_id=current_setting('app.tenant_id',true))
          WITH CHECK(tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT UPDATE ON platform.contextual_facet_policy_head TO search_app")
    op.execute("""ALTER TABLE platform.indexed_search_session
      ADD COLUMN search_contract text NOT NULL DEFAULT 'legacy-v1',
      ADD COLUMN contextual_compilation_id text,ADD COLUMN contextual_policy_revision bigint,
      ADD COLUMN contextual_policy_digest text,ADD COLUMN contextual_request jsonb,
      ADD COLUMN contextual_policy_binding jsonb,
      ADD FOREIGN KEY(tenant_id,contextual_compilation_id,contextual_policy_revision,contextual_policy_digest)
        REFERENCES platform.contextual_facet_policy_revision(tenant_id,compilation_id,revision,policy_digest),
      ADD CONSTRAINT contextual_session_contract CHECK(
        (search_contract='legacy-v1' AND contextual_compilation_id IS NULL AND contextual_policy_revision IS NULL
          AND contextual_policy_digest IS NULL AND contextual_request IS NULL AND contextual_policy_binding IS NULL)
        OR (search_contract='contextual-facets-v1' AND contextual_compilation_id IS NOT NULL
          AND contextual_policy_revision IS NOT NULL AND contextual_policy_digest IS NOT NULL
          AND contextual_request IS NOT NULL AND jsonb_typeof(contextual_request)='object'
          AND octet_length(contextual_request::text)<=16384
          AND contextual_request->>'grouping' IN ('none','canonical_group')
          AND (contextual_request->>'size')::integer BETWEEN 1 AND 100
          AND contextual_policy_binding IS NOT NULL AND jsonb_typeof(contextual_policy_binding)='object'
          AND octet_length(contextual_policy_binding::text)<=8192 AND facet_snapshot IS NOT NULL)),
      DROP CONSTRAINT indexed_group_metadata_pair,
      ADD CONSTRAINT indexed_group_metadata_pair CHECK(
        (search_contract='legacy-v1' AND ((indexed_item_total IS NULL)=(indexed_group_total IS NULL)))
        OR (search_contract='contextual-facets-v1' AND indexed_item_total IS NOT NULL AND
          ((contextual_request->>'grouping'='none' AND indexed_group_total IS NULL) OR
           (contextual_request->>'grouping'='canonical_group' AND indexed_group_total IS NOT NULL
             AND indexed_group_total BETWEEN 0 AND indexed_item_total))))""")
    op.execute("""CREATE TABLE platform.indexed_facet_boundary(
      tenant_id text NOT NULL,source_id text NOT NULL,token_hash text NOT NULL,
      facet_id text NOT NULL CHECK(facet_id ~ '^[a-z][a-z0-9_]{0,63}$'),page integer NOT NULL CHECK(page BETWEEN 0 AND 40),
      payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object' AND octet_length(payload::text)<=2048
        AND payload ?& ARRAY['input','output','metadata','digest','content_digest']
        AND payload-ARRAY['input','output','metadata','digest','content_digest']='{}'::jsonb
        AND COALESCE(payload->>'digest','') ~ '^[0-9a-f]{64}$'
        AND COALESCE(payload->>'content_digest','') ~ '^[0-9a-f]{64}$'
        AND jsonb_typeof(payload->'metadata'->'complete')='boolean'
        AND jsonb_typeof(payload->'metadata'->'next')='boolean'
        AND payload->'metadata' ?& ARRAY['complete','completion_reason','next']
        AND (payload->'metadata')-ARRAY['complete','completion_reason','next']='{}'::jsonb
        AND payload->'metadata'->>'completion_reason' IN ('window','exhausted','page_limit','state_limit','exploration_not_requested')
        AND (NOT (payload->'metadata'->>'complete')::boolean OR NOT (payload->'metadata'->>'next')::boolean)
        AND (page<40 OR NOT (payload->'metadata'->>'next')::boolean)
        AND ((page=0 AND payload->'input'='null'::jsonb) OR (page>0 AND jsonb_typeof(payload->'input')='object'))),
      PRIMARY KEY(tenant_id,source_id,token_hash,facet_id,page),
      FOREIGN KEY(tenant_id,source_id,token_hash) REFERENCES platform.indexed_search_session ON DELETE CASCADE)""")
    op.execute("ALTER TABLE platform.indexed_facet_boundary ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.indexed_facet_boundary FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON platform.indexed_facet_boundary FROM PUBLIC,search_worker,search_app")
    op.execute("GRANT SELECT,INSERT ON platform.indexed_facet_boundary TO search_app")
    scope = """tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)
      AND EXISTS(SELECT FROM platform.indexed_search_session s WHERE s.tenant_id=indexed_facet_boundary.tenant_id
        AND s.source_id=indexed_facet_boundary.source_id AND s.token_hash=indexed_facet_boundary.token_hash
        AND s.search_contract='contextual-facets-v1' AND s.expires_at>clock_timestamp())"""
    op.execute(
        f"CREATE POLICY owned_read ON platform.indexed_facet_boundary FOR SELECT USING({scope})"
    )
    op.execute(
        f"CREATE POLICY owned_insert ON platform.indexed_facet_boundary FOR INSERT WITH CHECK({scope})"
    )
    # Trigger covers direct SQL INSERTs too, with immutable row replay checked first.
    op.execute("""CREATE FUNCTION platform.guard_contextual_boundary() RETURNS trigger
      LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
      DECLARE saved jsonb; used bigint;
      BEGIN
        IF NOT platform.lock_contextual_session(NEW.token_hash) THEN RAISE EXCEPTION 'CONTEXTUAL_PARENT_REQUIRED'; END IF;
        IF EXISTS(SELECT FROM jsonb_each(NEW.payload) x WHERE x.key IN ('input','output') AND x.value<>'null'::jsonb AND
          (jsonb_typeof(x.value) IS DISTINCT FROM 'object' OR x.value-ARRAY['value']<>'{}'::jsonb OR
           jsonb_typeof(x.value->'value') IS DISTINCT FROM 'string' OR length(x.value->>'value') NOT BETWEEN 1 AND 128
           OR octet_length(x.value->>'value')>512 OR (x.value->>'value') ~ '[[:cntrl:]]')) THEN
          RAISE EXCEPTION 'operation_invalid' USING ERRCODE='P0401'; END IF;
        IF NEW.payload->'input'<>'null'::jsonb AND NEW.payload->'output'<>'null'::jsonb AND
          (NEW.payload->'output'->>'value') COLLATE "C" <= (NEW.payload->'input'->>'value') COLLATE "C" THEN
          RAISE EXCEPTION 'operation_invalid' USING ERRCODE='P0401'; END IF;
        SELECT payload INTO saved FROM platform.indexed_facet_boundary WHERE tenant_id=NEW.tenant_id
          AND source_id=NEW.source_id AND token_hash=NEW.token_hash AND facet_id=NEW.facet_id AND page=NEW.page;
        IF FOUND THEN
          IF saved=NEW.payload THEN RETURN NULL; END IF;
          RAISE EXCEPTION 'CONTEXTUAL_REPLAY_CONFLICT' USING ERRCODE='P0401';
        END IF;
        SELECT COALESCE(sum(octet_length(payload::text)+octet_length(facet_id)+32),0) INTO used
          FROM platform.indexed_facet_boundary WHERE tenant_id=NEW.tenant_id AND source_id=NEW.source_id AND token_hash=NEW.token_hash;
        IF used+octet_length(NEW.payload::text)+octet_length(NEW.facet_id)+32>65536 THEN
          RAISE EXCEPTION 'facet_state_limit' USING ERRCODE='P0401'; END IF;
        RETURN NEW;
      END $$""")
    op.execute(
        "CREATE TRIGGER guard_contextual_boundary BEFORE INSERT ON platform.indexed_facet_boundary FOR EACH ROW EXECUTE FUNCTION platform.guard_contextual_boundary()"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION platform.guard_contextual_boundary() FROM PUBLIC,search_app,search_worker"
    )
    op.execute("""CREATE FUNCTION platform.lock_contextual_session(p_token text) RETURNS boolean
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$ BEGIN
        PERFORM 1 FROM platform.indexed_search_session WHERE token_hash=p_token
          AND tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)
          AND principal_id=current_setting('app.principal_id',true)
          AND credential_version::text=current_setting('app.credential_version',true)
          AND search_contract='contextual-facets-v1' AND expires_at>clock_timestamp() FOR UPDATE;
        RETURN FOUND;
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.lock_contextual_session(text) FROM PUBLIC,search_worker"
    )
    op.execute("GRANT EXECUTE ON FUNCTION platform.lock_contextual_session(text) TO search_app")
    op.execute(VALIDATE)
    admitted = originals[signatures[0]].replace(
        "NOT IN ('lexical','profile')",
        "NOT IN ('lexical','profile','contextual_first','contextual_hits','contextual_facet')",
    )
    anchor = "IF p_operation->>'kind'='profile' THEN"
    assert anchor in admitted
    admitted = admitted.replace(
        anchor,
        """IF p_operation->>'kind' LIKE 'contextual_%' THEN
          IF NOT platform.validate_contextual_operation(p_generation,p_operation) THEN
            RAISE EXCEPTION 'Invalid contextual operation'; END IF;
        END IF;
        """
        + anchor,
    )
    op.execute(admitted)
    op.execute(FINALIZE)
    finalizer = originals[signatures[1]]
    anchor = "IF operation->>'kind'='lexical' THEN"
    assert anchor in finalizer
    finalizer = finalizer.replace(
        anchor,
        """IF operation->>'kind' LIKE 'contextual_%' THEN
          RETURN platform.finalize_contextual_request(p_lease,operation,p_result);
        ELSIF operation->>'kind'='lexical' THEN""",
    )
    finalizer = finalizer.replace(
        "IF saved.expires_at<=clock_timestamp()",
        "IF saved.search_contract<>'legacy-v1' THEN RETURN 'cursor_invalid'; END IF;\n            IF saved.expires_at<=clock_timestamp()",
    )
    op.execute(finalizer)
    for signature in signatures[2:]:
        source = originals[signature]
        anchor = "        IF p_session IS NOT NULL THEN"
        assert anchor in source
        source = source.replace(
            anchor,
            """        IF EXISTS(SELECT FROM platform.indexed_search_session WHERE token_hash=p_token
          AND search_contract<>'legacy-v1') THEN RETURN 'cursor_invalid'; END IF;
"""
            + anchor,
            1,
        )
        op.execute(source)

    for signature in (
        "validate_contextual_operation(uuid,jsonb)",
        "finalize_contextual_request(uuid,jsonb,jsonb)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION platform.{signature} FROM PUBLIC,search_worker")
        op.execute(f"GRANT EXECUTE ON FUNCTION platform.{signature} TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.search_request_lease
      WHERE indexed_request AND (expires_at>clock_timestamp() OR indexed_operation->>'kind' LIKE 'contextual_%')) OR
      EXISTS(SELECT FROM platform.indexed_search_session WHERE search_contract<>'legacy-v1') OR
      EXISTS(SELECT FROM platform.contextual_facet_policy_revision) THEN
      RAISE EXCEPTION 'Drain v2 sessions/leases and archive policy history before downgrade'; END IF; END $$""")
    for source in (
        op.get_bind()
        .execute(text("SELECT definition FROM platform.contextual_previous_function"))
        .scalars()
    ):
        op.execute(source)
    op.execute("DROP FUNCTION platform.finalize_contextual_request(uuid,jsonb,jsonb)")
    op.execute("DROP FUNCTION platform.validate_contextual_operation(uuid,jsonb)")
    op.execute("DROP TABLE platform.indexed_facet_boundary")
    op.execute("DROP FUNCTION platform.guard_contextual_boundary()")
    op.execute("DROP FUNCTION platform.lock_contextual_session(text)")
    op.execute("""ALTER TABLE platform.indexed_search_session DROP CONSTRAINT indexed_group_metadata_pair,
      DROP CONSTRAINT contextual_session_contract,DROP COLUMN search_contract,
      DROP COLUMN contextual_compilation_id,DROP COLUMN contextual_policy_revision,
      DROP COLUMN contextual_policy_digest,DROP COLUMN contextual_request,DROP COLUMN contextual_policy_binding,
      ADD CONSTRAINT indexed_group_metadata_pair CHECK((indexed_item_total IS NULL)=(indexed_group_total IS NULL))""")
    op.execute("DROP TABLE platform.contextual_facet_policy_head")
    op.execute("DROP TABLE platform.contextual_facet_policy_revision")
    op.execute("DROP TABLE platform.contextual_previous_function")


VALIDATE = """CREATE FUNCTION platform.validate_contextual_operation(g uuid,o jsonb) RETURNS boolean
  LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
  DECLARE policy platform.contextual_facet_policy_revision; saved platform.indexed_search_session;
    request jsonb:=o->'normalized'; binding jsonb:=o->'policy_binding'; descriptor jsonb;
    scopes jsonb; profile text; member_ids jsonb; selected jsonb; entry jsonb; scope_id text;
  BEGIN
    IF EXISTS(SELECT FROM unnest(ARRAY['token','request','security','digest','now','expiry','compilation','policy_digest']) k WHERE jsonb_typeof(o->k) IS DISTINCT FROM 'string')
      OR EXISTS(SELECT FROM unnest(ARRAY['page','size','limit','policy_revision','version','epoch']) k WHERE jsonb_typeof(o->k) IS DISTINCT FROM 'number')
      OR jsonb_typeof(o->'grouped') IS DISTINCT FROM 'boolean'
      OR jsonb_typeof(request) IS DISTINCT FROM 'object' OR jsonb_typeof(binding) IS DISTINCT FROM 'object'
      OR NOT(request ?& ARRAY['q','filters','sort','size','grouping','currency','amount_scale','category_scopes','profile_id','facet_groups','explore_facets'])
      OR request-ARRAY['q','filters','sort','size','grouping','currency','amount_scale','category_scopes','profile_id','facet_groups','explore_facets']<>'{}'::jsonb
      OR jsonb_typeof(request->'q') IS DISTINCT FROM 'string' OR length(request->>'q') NOT BETWEEN 1 AND 256
      OR jsonb_typeof(request->'filters') IS DISTINCT FROM 'array' OR jsonb_array_length(request->'filters')>16
      OR jsonb_typeof(request->'category_scopes') IS DISTINCT FROM 'array'
      OR jsonb_typeof(binding->'groups') IS DISTINCT FROM 'array'
      OR request->>'grouping' IS NULL OR jsonb_typeof(request->'explore_facets') IS DISTINCT FROM 'boolean'
      OR jsonb_typeof(request->'size') IS DISTINCT FROM 'number'
      OR NOT(binding ?& ARRAY['profile','taxonomy','members_digest','groups','explore'])
      OR binding-ARRAY['profile','taxonomy','members_digest','groups','explore']<>'{}'::jsonb THEN RETURN false; END IF;
    IF g IS NULL OR NOT(o ?& ARRAY['token','page','request','security','digest','version','epoch','pit','now','expiry','size','grouped','limit','compilation','policy_revision','policy_digest','normalized','policy_binding'])
      OR (o->>'token') !~ '^[0-9a-f]{64}$' OR (o->>'page')::integer NOT BETWEEN 0 AND 100000
      OR (o->>'size')::integer NOT BETWEEN 1 AND 100 OR (o->>'limit')::integer NOT BETWEEN 1 AND 128
      OR jsonb_typeof(o->'grouped')<>'boolean' OR octet_length(request::text)>16384
      OR octet_length(binding::text)>8192 OR jsonb_typeof(request)<>'object' OR jsonb_typeof(binding)<>'object'
      OR request->>'grouping' NOT IN ('none','canonical_group')
      OR (request->>'size')::integer<>(o->>'size')::integer
      OR (request->>'grouping'='canonical_group')<>(o->>'grouped')::boolean
      OR jsonb_typeof(request->'explore_facets')<>'boolean'
      OR binding->'explore' IS DISTINCT FROM request->'explore_facets'
      OR (o->>'expiry')::timestamptz>(o->>'now')::timestamptz+interval '120 seconds'
      OR (o->>'expiry')::timestamptz<=(o->>'now')::timestamptz
      THEN RETURN false; END IF;
    SELECT * INTO policy FROM platform.contextual_facet_policy_revision WHERE
      tenant_id=current_setting('app.tenant_id',true) AND compilation_id=o->>'compilation'
      AND revision=(o->>'policy_revision')::bigint AND policy_digest=o->>'policy_digest'
      AND compiled_semantic_digest=o->>'digest';
    IF NOT FOUND OR NOT EXISTS(SELECT FROM platform.search_generation WHERE generation_id=g
      AND tenant_id=policy.tenant_id AND compilation_id=policy.compilation_id
      AND compiled_semantic_digest=policy.compiled_semantic_digest) THEN RETURN false; END IF;
    scopes:=request->'category_scopes';
    IF jsonb_typeof(scopes)<>'array' OR jsonb_array_length(scopes)>16 THEN RETURN false; END IF;
    FOR scope_id IN SELECT jsonb_array_elements_text(scopes) LOOP
      IF NOT (policy.bundle->'members' ? scope_id) THEN RETURN false; END IF;
    END LOOP;
    IF jsonb_array_length(scopes)=1 THEN
      SELECT value->>'profile_id' INTO profile FROM jsonb_array_elements(policy.bundle->'normalized'->'scopes') WHERE value->>'id'=scopes->>0;
    END IF;
    IF binding->>'profile' IS DISTINCT FROM profile OR
      (request->>'profile_id' IS NOT NULL AND request->>'profile_id' IS DISTINCT FROM profile) THEN RETURN false; END IF;
    IF binding->'taxonomy' IS DISTINCT FROM (CASE WHEN policy.bundle->'normalized'->'taxonomy'='null'::jsonb THEN 'null'::jsonb ELSE jsonb_build_object('id',policy.bundle->'normalized'->'taxonomy'->'id','revision',policy.bundle->'normalized'->'taxonomy'->'revision') END)
      OR binding->>'members_digest' IS DISTINCT FROM (
        SELECT 'sha256:'||encode(sha256(convert_to('['||COALESCE(string_agg(to_json(v)::text,',' ORDER BY v COLLATE "C"),'')||']','UTF8')),'hex') FROM
        (SELECT DISTINCT jsonb_array_elements_text(policy.bundle->'members'->s) v FROM jsonb_array_elements_text(scopes) s) members)
      OR (SELECT count(*) FROM jsonb_array_elements_text(scopes))<>(SELECT count(DISTINCT value) FROM jsonb_array_elements_text(scopes)) THEN RETURN false; END IF;
    FOR entry IN SELECT value||jsonb_build_object('_sort',false) FROM jsonb_array_elements(request->'filters') UNION ALL
      SELECT (request->'sort')||jsonb_build_object('_sort',true) WHERE request->'sort'<>'null'::jsonb LOOP
      SELECT value INTO descriptor FROM platform.lexical_registry_compilation c,
        jsonb_array_elements(c.compiled_artifact->'registry_fields') WHERE c.tenant_id=policy.tenant_id
        AND c.compilation_id=policy.compilation_id AND value->>'name'=entry->>'field';
      IF descriptor IS NULL OR (descriptor->>'path' IN ('category_ids','category_direct_ids') AND NOT (entry->>'_sort')::boolean) THEN RETURN false; END IF;
      IF descriptor->>'path' LIKE 'attributes.%' AND (profile IS NULL OR NOT EXISTS(
        SELECT FROM jsonb_array_elements(policy.bundle->'normalized'->'scopes') x WHERE x->>'id'=scopes->>0
          AND x->'attribute_filter_fields' ? (entry->>'field'))) THEN RETURN false; END IF;
    END LOOP;
    IF binding->'groups' IS DISTINCT FROM request->'facet_groups' OR jsonb_typeof(binding->'groups')<>'array'
      OR jsonb_array_length(binding->'groups')>4
      OR (SELECT count(*) FROM jsonb_array_elements(binding->'groups'))<>(SELECT count(DISTINCT x->>'id') FROM jsonb_array_elements(binding->'groups') x) THEN RETURN false; END IF;
    FOR entry IN SELECT value FROM jsonb_array_elements(binding->'groups') LOOP
      descriptor:=policy.bundle->'facets'->(entry->>'id');
      IF descriptor IS NULL OR jsonb_typeof(entry->'id') IS DISTINCT FROM 'string' OR jsonb_typeof(entry->'limit') IS DISTINCT FROM 'number' OR (entry->>'limit')::integer NOT BETWEEN 1 AND 20
        OR (descriptor->>'scope' IS NOT NULL AND (profile IS NULL OR descriptor->>'scope' IS DISTINCT FROM scopes->>0))
        OR (descriptor->'domain'->>'kind'='fixed' AND jsonb_array_length(descriptor->'domain'->'values')>(entry->>'limit')::integer)
        OR (descriptor->'domain'->>'kind'='fixed_scopes' AND jsonb_array_length(descriptor->'domain'->'scope_ids')>(entry->>'limit')::integer)
        THEN RETURN false; END IF;
    END LOOP;
    IF o->>'kind'<>'contextual_first' THEN
      SELECT * INTO saved FROM platform.indexed_search_session WHERE token_hash=o->>'token';
      IF NOT FOUND OR saved.search_contract<>'contextual-facets-v1' OR
        ROW(saved.generation_id,saved.compiled_semantic_digest,saved.request_hash,saved.security_hash,saved.pit_id,saved.frozen_at,saved.expires_at,saved.contextual_policy_revision,saved.contextual_policy_digest,saved.contextual_request,saved.contextual_policy_binding)
        IS DISTINCT FROM ROW(g,o->>'digest',o->>'request',o->>'security',o->>'pit',(o->>'now')::timestamptz,(o->>'expiry')::timestamptz,(o->>'policy_revision')::bigint,o->>'policy_digest',request,binding)
        THEN RETURN false; END IF;
      IF o->>'kind'='contextual_hits' AND NOT EXISTS(SELECT FROM platform.indexed_search_boundary
        WHERE token_hash=saved.token_hash AND page=(o->>'page')::integer AND boundary=o->'after') THEN RETURN false; END IF;
      IF o->>'kind'='contextual_facet' THEN
        IF (o->>'page')::integer NOT BETWEEN 1 AND 40 OR NOT EXISTS(SELECT FROM jsonb_array_elements(binding->'groups') x WHERE x->>'id'=o->>'facet')
          OR NOT EXISTS(SELECT FROM platform.indexed_facet_boundary WHERE token_hash=saved.token_hash
            AND facet_id=o->>'facet' AND page=(o->>'page')::integer-1 AND payload->'output'=o->'after'
            AND (payload->'metadata'->>'next')::boolean AND payload->>'digest'=o->>'input_digest')
          OR policy.bundle->'facets'->(o->>'facet')->'browse_size' IS DISTINCT FROM o->'browse_size'
          THEN RETURN false; END IF;
      END IF;
    ELSIF (o->>'page')::integer<>0 OR o->'pit'<>'null'::jsonb THEN RETURN false;
    END IF;
    RETURN true;
  EXCEPTION WHEN data_exception THEN RETURN false;
  END $$"""

FINALIZE = """CREATE FUNCTION platform.finalize_contextual_request(p_lease uuid,o jsonb,r jsonb) RETURNS text
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
  DECLARE saved platform.indexed_search_session; b jsonb; actual jsonb; status text;
    tenant text:=current_setting('app.tenant_id',true); source text:=current_setting('app.source_id',true);
    retained boolean; logical_page integer:=(o->>'page')::integer; admitted jsonb;
    committed jsonb:='[]'::jsonb; snapshot jsonb; actual_security text[]; expected_security text[]; used bigint;
  BEGIN
    -- A direct call must possess the same unguessable committed capability.
    admitted:=platform.begin_indexed_finalization(p_lease,o->>'binding');
    IF admitted IS DISTINCT FROM o THEN RETURN 'capability_invalid'; END IF;
    SELECT suppressed_items INTO actual_security FROM platform.indexed_search_security WHERE tenant_id=tenant;
    expected_security:=ARRAY(SELECT jsonb_array_elements_text(o->'suppressed'));
    actual_security:=COALESCE(actual_security,ARRAY[]::text[]);
    IF NOT(actual_security @> expected_security AND expected_security @> actual_security) THEN RETURN 'stale'; END IF;
    IF NOT platform.validate_contextual_operation((o->>'generation')::uuid,o) THEN RETURN 'cursor_invalid'; END IF;
    IF (o->>'expiry')::timestamptz<=clock_timestamp() THEN RETURN 'expired'; END IF;
    IF jsonb_typeof(r) IS DISTINCT FROM 'object' OR NOT(r ?& ARRAY['pit','more','boundary','groups','item_total','group_total','facets','boundaries'])
      OR r-ARRAY['pit','more','boundary','groups','item_total','group_total','facets','boundaries']<>'{}'::jsonb
      OR jsonb_typeof(r->'pit') IS DISTINCT FROM 'string' OR length(r->>'pit') NOT BETWEEN 1 AND 16384
      OR jsonb_typeof(r->'more') IS DISTINCT FROM 'boolean' OR jsonb_typeof(r->'boundaries') IS DISTINCT FROM 'array'
      OR jsonb_array_length(r->'boundaries')>4 THEN RETURN 'operation_invalid'; END IF;
    IF o->>'kind'<>'contextual_first' AND r->>'pit' IS DISTINCT FROM o->>'pit' THEN RETURN 'cursor_invalid'; END IF;
    IF (o->>'kind'='contextual_hits' AND r->'boundaries'<>'[]'::jsonb) OR
      (o->>'kind'='contextual_facet' AND (jsonb_array_length(r->'boundaries')<>1 OR r->'more'<>'false'::jsonb
        OR r->'boundary'<>'null'::jsonb OR r->'groups'<>'null'::jsonb OR r->'facets'<>'null'::jsonb))
      THEN RETURN 'operation_invalid'; END IF;
    IF o->>'kind'<>'contextual_facet' AND (jsonb_typeof(r->'item_total')<>'number'
      OR (r->>'item_total')::bigint<0 OR ((o->>'grouped')::boolean AND (jsonb_typeof(r->'group_total')<>'number'
        OR (r->>'group_total')::bigint NOT BETWEEN 0 AND (r->>'item_total')::bigint))
      OR (NOT (o->>'grouped')::boolean AND r->'group_total'<>'null'::jsonb)) THEN RETURN 'operation_invalid'; END IF;
    IF (r->>'more')::boolean AND (logical_page>=100000 OR jsonb_typeof(r->'boundary')<>'array'
      OR octet_length((r->'boundary')::text)>8192) THEN RETURN 'operation_invalid'; END IF;
    IF NOT (r->>'more')::boolean AND (r->'boundary'<>'null'::jsonb OR r->'groups'<>'null'::jsonb) THEN RETURN 'operation_invalid'; END IF;
    BEGIN
      IF o->>'kind'='contextual_first' THEN
        retained:=(r->>'more')::boolean OR ((o->'normalized'->>'explore_facets')::boolean AND jsonb_array_length(o->'policy_binding'->'groups')>0);
        IF jsonb_typeof(r->'facets') IS DISTINCT FROM 'object' OR octet_length((r->'facets')::text)>65536 THEN RETURN 'response_limit'; END IF;
        IF retained THEN
          PERFORM pg_advisory_xact_lock(hashtextextended('indexed-search:'||tenant||':'||source,0));
          DELETE FROM platform.indexed_search_session WHERE expires_at<=clock_timestamp();
          SELECT * INTO saved FROM platform.indexed_search_session WHERE token_hash=o->>'token';
          IF FOUND THEN
            IF NOT platform.lock_contextual_session(o->>'token') OR
              ROW(saved.generation_id::text,saved.compiled_semantic_digest,saved.request_hash,saved.security_hash,saved.pit_id,saved.contextual_request,saved.contextual_policy_binding,saved.indexed_item_total,saved.indexed_group_total)
              IS DISTINCT FROM ROW(o->>'generation',o->>'digest',o->>'request',o->>'security',r->>'pit',o->'normalized',o->'policy_binding',(r->>'item_total')::bigint,(r->>'group_total')::bigint)
              THEN RAISE EXCEPTION 'cursor_invalid' USING ERRCODE='P0401'; END IF;
            snapshot:=saved.facet_snapshot;
            IF snapshot->'availability' IS DISTINCT FROM r->'facets'->'availability' OR
              (SELECT jsonb_agg(value-ARRAY['complete','completion_reason','more_cursor']) FROM jsonb_array_elements(snapshot->'facets')) IS DISTINCT FROM
              (SELECT jsonb_agg(value-ARRAY['complete','completion_reason','more_cursor']) FROM jsonb_array_elements(r->'facets'->'facets'))
              THEN RAISE EXCEPTION 'boundary_conflict' USING ERRCODE='P0401'; END IF;
          ELSE
          IF platform.admitted_indexed_cursor_count(p_lease)>=(o->>'limit')::integer THEN
            RAISE EXCEPTION 'limit' USING ERRCODE='P0401'; END IF;
          INSERT INTO platform.indexed_search_session
            (tenant_id,source_id,token_hash,principal_id,credential_version,generation_id,generation_version,generation_epoch,
             compiled_semantic_digest,request_hash,security_hash,pit_id,frozen_at,expires_at,indexed_item_total,indexed_group_total,
             facet_snapshot,search_contract,contextual_compilation_id,contextual_policy_revision,contextual_policy_digest,contextual_request,contextual_policy_binding)
          VALUES(tenant,source,o->>'token',current_setting('app.principal_id',true),current_setting('app.credential_version',true)::bigint,
            (o->>'generation')::uuid,(o->>'version')::bigint,(o->>'epoch')::bigint,o->>'digest',o->>'request',o->>'security',r->>'pit',
            (o->>'now')::timestamptz,(o->>'expiry')::timestamptz,(r->>'item_total')::bigint,(r->>'group_total')::bigint,
            r->'facets','contextual-facets-v1',o->>'compilation',(o->>'policy_revision')::bigint,o->>'policy_digest',o->'normalized',o->'policy_binding');
          snapshot:=r->'facets';
          END IF;
        END IF;
      ELSE
        IF NOT platform.lock_contextual_session(o->>'token') THEN RETURN 'cursor_invalid'; END IF;
        SELECT * INTO saved FROM platform.indexed_search_session WHERE token_hash=o->>'token';
        IF NOT FOUND THEN RAISE EXCEPTION 'cursor_invalid' USING ERRCODE='P0401'; END IF;
        IF o->>'kind'='contextual_hits' AND (r->'facets'<>'null'::jsonb OR
          ROW(saved.indexed_item_total,saved.indexed_group_total) IS DISTINCT FROM ROW((r->>'item_total')::bigint,(r->>'group_total')::bigint)) THEN RETURN 'operation_invalid'; END IF;
        retained:=true;
      END IF;
      IF retained THEN
        FOR b IN SELECT value FROM jsonb_array_elements(r->'boundaries') LOOP
          IF NOT(b ?& ARRAY['facet','page','payload']) OR b-ARRAY['facet','page','payload']<>'{}'::jsonb
            OR NOT EXISTS(SELECT FROM jsonb_array_elements(o->'policy_binding'->'groups') x,
              platform.contextual_facet_policy_revision p WHERE p.tenant_id=tenant AND p.compilation_id=o->>'compilation'
              AND p.revision=(o->>'policy_revision')::bigint AND x->>'id'=b->>'facet'
              AND p.bundle->'facets'->(b->>'facet')->'domain'->>'kind'='open_keyword')
            OR (b->>'page')::integer<>(CASE WHEN o->>'kind'='contextual_first' THEN 0 ELSE logical_page END)
            OR (o->>'kind'='contextual_facet' AND (b->>'facet' IS DISTINCT FROM o->>'facet' OR b->'payload'->'input' IS DISTINCT FROM o->'after'))
            OR jsonb_typeof(b->'payload'->'metadata'->'complete') IS DISTINCT FROM 'boolean'
            OR jsonb_typeof(b->'payload'->'metadata'->'next') IS DISTINCT FROM 'boolean'
            OR COALESCE(b->'payload'->>'digest','') !~ '^[0-9a-f]{64}$'
            OR COALESCE(b->'payload'->>'content_digest','') !~ '^[0-9a-f]{64}$'
            OR (b->'payload')-ARRAY['input','output','metadata','digest','content_digest']<>'{}'::jsonb
            THEN RAISE EXCEPTION 'operation_invalid' USING ERRCODE='P0401'; END IF;
          SELECT fb.payload INTO actual FROM platform.indexed_facet_boundary fb WHERE fb.token_hash=o->>'token' AND fb.facet_id=b->>'facet' AND fb.page=(b->>'page')::integer;
          IF FOUND THEN
            -- Metadata/digest are the committed publication, resolved before new-row limits.
            IF actual-ARRAY['metadata','digest'] IS DISTINCT FROM (b->'payload')-ARRAY['metadata','digest'] THEN
              RAISE EXCEPTION 'boundary_conflict' USING ERRCODE='P0401'; END IF;
          ELSE
            -- A sibling may consume the next-row reservation during engine I/O.
            -- Refuse that unpublished result atomically; never publish a cursor
            -- whose eligibility was already lost. Existing replay rows bypass
            -- this new-work check and retain their committed metadata/digest.
            SELECT COALESCE(sum(octet_length(payload::text)+octet_length(facet_id)+32),0) INTO used
              FROM platform.indexed_facet_boundary WHERE token_hash=o->>'token';
            IF (b->'payload'->'metadata'->>'next')::boolean AND
              used+octet_length((b->'payload')::text)+octet_length(b->>'facet')+32+2144>65536 THEN
              RAISE EXCEPTION 'facet_state_limit' USING ERRCODE='P0401'; END IF;
            INSERT INTO platform.indexed_facet_boundary VALUES(tenant,source,o->>'token',b->>'facet',(b->>'page')::integer,b->'payload');
            actual:=b->'payload';
          END IF;
          committed:=committed||jsonb_build_array(jsonb_build_object('facet',b->>'facet','payload',actual));
        END LOOP;
        IF o->>'kind'<>'contextual_facet' AND (r->>'more')::boolean THEN
          IF (o->>'grouped')::boolean THEN
            IF jsonb_typeof(r->'groups') IS DISTINCT FROM 'array' OR jsonb_array_length(r->'groups')<>(o->>'size')::integer THEN
              RAISE EXCEPTION 'operation_invalid' USING ERRCODE='P0401'; END IF;
            INSERT INTO platform.indexed_search_group(tenant_id,source_id,token_hash,page,slot,group_key)
              SELECT tenant,source,o->>'token',logical_page,(ordinality-1)::integer,value FROM jsonb_array_elements_text(r->'groups') WITH ORDINALITY ON CONFLICT DO NOTHING;
            SELECT jsonb_agg(g.group_key ORDER BY g.slot) INTO actual FROM platform.indexed_search_group g WHERE g.token_hash=o->>'token' AND g.page=logical_page;
            IF actual IS DISTINCT FROM r->'groups' THEN RAISE EXCEPTION 'group_conflict' USING ERRCODE='P0401'; END IF;
          ELSIF r->'groups'<>'null'::jsonb THEN RAISE EXCEPTION 'operation_invalid' USING ERRCODE='P0401'; END IF;
          INSERT INTO platform.indexed_search_boundary(tenant_id,source_id,token_hash,page,boundary)
            VALUES(tenant,source,o->>'token',logical_page+1,r->'boundary') ON CONFLICT DO NOTHING;
          SELECT h.boundary INTO actual FROM platform.indexed_search_boundary h WHERE h.token_hash=o->>'token' AND h.page=logical_page+1;
          IF actual IS DISTINCT FROM r->'boundary' THEN RAISE EXCEPTION 'boundary_conflict' USING ERRCODE='P0401'; END IF;
        END IF;
      END IF;
      PERFORM platform.release_search_budget(p_lease);
    EXCEPTION WHEN SQLSTATE 'P0401' THEN RETURN SQLERRM;
      WHEN check_violation THEN IF o->>'kind'='contextual_facet' THEN RETURN 'facet_state_limit'; ELSE RETURN 'response_limit'; END IF;
    END;
    RETURN jsonb_build_object('status','ok','boundaries',committed,'snapshot',snapshot)::text;
  END $$"""
