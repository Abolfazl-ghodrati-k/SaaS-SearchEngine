"""Category-first ranking plans; legacy soft contexts retain their original order."""

from alembic import op
from sqlalchemy import text

revision = "0109"
down_revision = "0108"
branch_labels = None
depends_on = None

SIGNATURE = "platform.valid_category_ranking_plan(uuid,jsonb)"
VALIDATOR = "platform.validate_contextual_operation(uuid,jsonb)"
HELPER = """CREATE FUNCTION platform.valid_category_ranking_plan(g uuid,p jsonb)
  RETURNS boolean LANGUAGE plpgsql STABLE SECURITY INVOKER
  SET search_path=pg_catalog,pg_temp AS $$
  DECLARE member jsonb; legacy jsonb;
  BEGIN
    IF p->>'schema_version'='category-soft-1' THEN
      RETURN platform.valid_category_soft_plan(g,p); END IF;
    IF jsonb_typeof(p) IS DISTINCT FROM 'object' OR octet_length(p::text)>4096
      OR NOT(p ?& ARRAY['schema_version','binding','input_sha256','resolver','category_ids','proofs','weight'])
      OR p-ARRAY['schema_version','binding','input_sha256','resolver','category_ids','proofs','weight']<>'{}'::jsonb
      OR p->>'schema_version' IS DISTINCT FROM 'category-priority-1'
      OR jsonb_typeof(p->'weight') IS DISTINCT FROM 'number'
      OR jsonb_typeof(p->'category_ids') IS DISTINCT FROM 'array'
      OR jsonb_typeof(p->'proofs') IS DISTINCT FROM 'array' THEN RETURN false; END IF;
    IF (p->>'weight')::numeric<>1.0 OR jsonb_array_length(p->'category_ids') NOT BETWEEN 1 AND 16
      OR jsonb_array_length(p->'proofs') NOT BETWEEN 1 AND 32 THEN RETURN false; END IF;
    FOR member IN SELECT value FROM jsonb_array_elements(p->'category_ids') LOOP
      IF jsonb_typeof(member) IS DISTINCT FROM 'string' OR NOT EXISTS(
        SELECT FROM jsonb_array_elements(p->'proofs') x WHERE x->'category_id'=member)
        THEN RETURN false; END IF;
    END LOOP;
    IF (SELECT count(*) FROM jsonb_array_elements(p->'category_ids'))<>
      (SELECT count(DISTINCT value) FROM jsonb_array_elements(p->'category_ids')) THEN RETURN false; END IF;
    -- Reuse the already qualified scope/provenance/proof validation. This local
    -- projection does not become a persisted plan or select a representative class.
    legacy:=(p-'category_ids')||jsonb_build_object('schema_version','category-soft-1',
      'category_id',(p->'proofs'->-1)->>'category_id','weight',0.10);
    RETURN platform.valid_category_soft_plan(g,legacy);
  END $$"""


def definition(signature: str) -> str:
    return str(
        op.get_bind()
        .execute(text("SELECT pg_get_functiondef(CAST(:s AS regprocedure))"), {"s": signature})
        .scalar_one()
    )


def upgrade() -> None:
    previous = definition(SIGNATURE)
    validator = definition(VALIDATOR)
    op.execute(
        "CREATE TABLE platform.category_priority_previous_function(definition text NOT NULL)"
    )
    op.execute(
        "REVOKE ALL ON platform.category_priority_previous_function FROM PUBLIC,search_app,search_worker"
    )
    op.get_bind().execute(
        text("INSERT INTO platform.category_priority_previous_function VALUES(:d)"), {"d": previous}
    )
    op.execute(
        "ALTER FUNCTION platform.valid_category_ranking_plan(uuid,jsonb) RENAME TO valid_category_soft_plan"
    )
    op.execute(HELPER)
    op.execute(
        "REVOKE ALL ON FUNCTION platform.valid_category_ranking_plan(uuid,jsonb) FROM PUBLIC,search_worker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.valid_category_ranking_plan(uuid,jsonb) TO search_app"
    )
    op.execute(validator)


def downgrade() -> None:
    op.execute(
        "LOCK TABLE platform.search_request_lease,platform.indexed_search_session IN SHARE ROW EXCLUSIVE MODE"
    )
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.indexed_search_session
        WHERE contextual_policy_binding->'category_ranking'->>'schema_version'='category-priority-1')
        OR EXISTS(SELECT FROM platform.search_request_lease
        WHERE indexed_operation->'policy_binding'->'category_ranking'->>'schema_version'='category-priority-1')
        THEN RAISE EXCEPTION 'Drain category priority contexts and leases before downgrade'; END IF;
    END $$""")
    previous = str(
        op.get_bind()
        .execute(text("SELECT definition FROM platform.category_priority_previous_function"))
        .scalar_one()
    )
    op.execute(previous.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute("DROP FUNCTION platform.valid_category_soft_plan(uuid,jsonb)")
    op.execute("DROP TABLE platform.category_priority_previous_function")
