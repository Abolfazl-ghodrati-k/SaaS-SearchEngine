"""Bounded optional category ranking decisions in immutable V2 contexts."""

from alembic import op
from sqlalchemy import text

revision = "0108"
down_revision = "0107"
branch_labels = None
depends_on = None

SIGNATURE = "platform.validate_contextual_operation(uuid,jsonb)"
KEYS = "'profile','taxonomy','members_digest','groups','explore'"
CLOSED_KEYS = f"OR binding-ARRAY[{KEYS}]<>'{{}}'::jsonb"
ANCHOR = "    scopes:=request->'category_scopes';"
VALIDATE = """    IF binding ? 'category_ranking' AND (
      NOT platform.valid_category_ranking_plan(g,binding->'category_ranking')
      OR COALESCE(request->'protected_identifiers','[]'::jsonb)<>'[]'::jsonb
      OR request->'category_scopes'<>'[]'::jsonb OR request->'sort'<>'null'::jsonb
      OR request->>'grouping'<>'none' OR COALESCE(request->>'text_mode','any_words')<>'any_words')
      THEN RETURN false; END IF;
"""

HELPER = """CREATE FUNCTION platform.valid_category_ranking_plan(g uuid,p jsonb)
  RETURNS boolean LANGUAGE plpgsql STABLE SECURITY INVOKER
  SET search_path=pg_catalog,pg_temp AS $$
  DECLARE b jsonb; s jsonb; proof jsonb; n text;
  BEGIN
    IF jsonb_typeof(p) IS DISTINCT FROM 'object' OR octet_length(p::text)>4096
      OR NOT(p ?& ARRAY['schema_version','binding','input_sha256','resolver','category_id','proofs','weight'])
      OR p-ARRAY['schema_version','binding','input_sha256','resolver','category_id','proofs','weight']<>'{}'::jsonb
      OR p->>'schema_version' IS DISTINCT FROM 'category-soft-1'
      OR jsonb_typeof(p->'weight') IS DISTINCT FROM 'number'
      OR jsonb_typeof(p->'category_id') IS DISTINCT FROM 'string'
      OR length(p->>'category_id') NOT BETWEEN 1 AND 128
      OR jsonb_typeof(p->'input_sha256') IS DISTINCT FROM 'string'
      OR p->>'input_sha256' !~ '^sha256:[0-9a-f]{64}$'
      OR jsonb_typeof(p->'resolver') IS DISTINCT FROM 'object'
      OR jsonb_typeof(p->'proofs') IS DISTINCT FROM 'array'
      THEN RETURN false; END IF;
    IF NOT(p->'resolver' ?& ARRAY['resolver_id','revision','kind','model','calibration_version'])
      OR (p->'resolver')-ARRAY['resolver_id','revision','kind','model','calibration_version']<>'{}'::jsonb
      OR jsonb_typeof(p->'resolver'->'resolver_id') IS DISTINCT FROM 'string'
      OR length(p->'resolver'->>'resolver_id') NOT BETWEEN 1 AND 128
      OR jsonb_typeof(p->'resolver'->'revision') IS DISTINCT FROM 'string'
      OR p->'resolver'->>'revision' !~ '^sha256:[0-9a-f]{64}$'
      OR p->'resolver'->>'kind' NOT IN ('baseline','model','combined') THEN RETURN false; END IF;
    IF (p->>'weight')::numeric<=0 OR (p->>'weight')::numeric>0.10
      OR jsonb_array_length(p->'proofs') NOT BETWEEN 1 AND 32 THEN RETURN false; END IF;
    b:=p->'binding'; s:=b->'scope';
    IF jsonb_typeof(b) IS DISTINCT FROM 'object' OR jsonb_typeof(s) IS DISTINCT FROM 'object'
      OR NOT(b ?& ARRAY['scope','taxonomy_version','profile_version'])
      OR b-ARRAY['scope','taxonomy_version','profile_version']<>'{}'::jsonb
      OR jsonb_typeof(b->'taxonomy_version') IS DISTINCT FROM 'string'
      OR b->>'taxonomy_version' !~ '^sha256:[0-9a-f]{64}$'
      OR jsonb_typeof(b->'profile_version') IS DISTINCT FROM 'string'
      OR b->>'profile_version' !~ '^sha256:[0-9a-f]{64}$'
      OR NOT(s ?& ARRAY['tenant_id','source_ids','generation_id','generation_version','generation_epoch'])
      OR s-ARRAY['tenant_id','source_ids','generation_id','generation_version','generation_epoch']<>'{}'::jsonb
      OR s->>'tenant_id' IS DISTINCT FROM current_setting('app.tenant_id',true)
      OR s->'source_ids' IS DISTINCT FROM jsonb_build_array(current_setting('app.source_id',true))
      OR s->>'generation_id' IS DISTINCT FROM g::text
      THEN RETURN false; END IF;
    FOREACH n IN ARRAY ARRAY['generation_version','generation_epoch'] LOOP
      IF jsonb_typeof(s->n) IS DISTINCT FROM 'number' THEN RETURN false; END IF;
      IF (s->>n)::numeric NOT BETWEEN 1 AND 9223372036854775807
        OR (s->>n)::numeric<>trunc((s->>n)::numeric) THEN RETURN false; END IF;
    END LOOP;
    FOR proof IN SELECT value FROM jsonb_array_elements(p->'proofs') LOOP
      IF jsonb_typeof(proof) IS DISTINCT FROM 'object'
        OR NOT(proof ?& ARRAY['category_id','incarnation','head_revision'])
        OR proof-ARRAY['category_id','incarnation','head_revision']<>'{}'::jsonb
        OR jsonb_typeof(proof->'category_id') IS DISTINCT FROM 'string'
        OR length(proof->>'category_id') NOT BETWEEN 1 AND 128
        OR jsonb_typeof(proof->'incarnation') IS DISTINCT FROM 'string'
        OR proof->>'incarnation' !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        OR jsonb_typeof(proof->'head_revision') IS DISTINCT FROM 'number' THEN RETURN false; END IF;
      IF (proof->>'head_revision')::numeric NOT BETWEEN 1 AND 9223372036854775807
        OR (proof->>'head_revision')::numeric<>trunc((proof->>'head_revision')::numeric)
        THEN RETURN false; END IF;
    END LOOP;
    IF (p->'proofs'->-1)->>'category_id' IS DISTINCT FROM p->>'category_id'
      OR (SELECT count(*) FROM jsonb_array_elements(p->'proofs'))<>
        (SELECT count(DISTINCT value->>'category_id') FROM jsonb_array_elements(p->'proofs'))
      THEN RETURN false; END IF;
    RETURN true;
  END $$"""


def upgrade() -> None:
    source = str(
        op.get_bind()
        .execute(
            text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
            {"signature": SIGNATURE},
        )
        .scalar_one()
    )
    if source.count(CLOSED_KEYS) != 1 or source.count(ANCHOR) != 1:
        raise RuntimeError(
            "Unexpected contextual validator; review before category ranking upgrade"
        )
    op.execute("CREATE TABLE platform.category_ranking_previous_function(definition text NOT NULL)")
    op.execute(
        "REVOKE ALL ON platform.category_ranking_previous_function FROM PUBLIC,search_app,search_worker"
    )
    op.get_bind().execute(
        text("INSERT INTO platform.category_ranking_previous_function VALUES(:source)"),
        {"source": source},
    )
    op.execute(HELPER)
    op.execute(
        "REVOKE ALL ON FUNCTION platform.valid_category_ranking_plan(uuid,jsonb) FROM PUBLIC,search_worker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.valid_category_ranking_plan(uuid,jsonb) TO search_app"
    )
    op.execute(
        source.replace(
            CLOSED_KEYS, f"OR binding-ARRAY[{KEYS},'category_ranking']<>'{{}}'::jsonb", 1
        ).replace(ANCHOR, VALIDATE + ANCHOR, 1)
    )


def downgrade() -> None:
    op.execute(
        "LOCK TABLE platform.search_request_lease,platform.indexed_search_session IN SHARE ROW EXCLUSIVE MODE"
    )
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.indexed_search_session WHERE contextual_policy_binding ? 'category_ranking')
        OR EXISTS(SELECT FROM platform.search_request_lease WHERE indexed_operation->'policy_binding' ? 'category_ranking')
        THEN RAISE EXCEPTION 'Drain category ranking contexts and leases before downgrade'; END IF;
    END $$""")
    source = str(
        op.get_bind()
        .execute(text("SELECT definition FROM platform.category_ranking_previous_function"))
        .scalar_one()
    )
    op.execute(source)
    op.execute("DROP FUNCTION platform.valid_category_ranking_plan(uuid,jsonb)")
    op.execute("DROP TABLE platform.category_ranking_previous_function")
