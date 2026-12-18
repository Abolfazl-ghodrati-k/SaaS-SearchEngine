"""Freeze one title spelling in category ranking contexts."""

from alembic import op
from sqlalchemy import text

revision = "0111"
down_revision = "0110"
branch_labels = None
depends_on = None

ANCHOR = "    IF p->>'schema_version'='category-soft-1' THEN"
# Project to 0109 only after checking the new field. All scope, vocabulary of
# allowed keys, weight and proof checks below still apply to the remaining plan.
CHECK = """    IF p->>'schema_version'='category-priority-3' THEN
      IF octet_length(p::text)>4096
        OR jsonb_typeof(p->'title_spelling') IS DISTINCT FROM 'string'
        OR (p->>'title_spelling') COLLATE "C" !~ '^[ء-غف-يپچژکگۀی]{2,64}( [ء-غف-يپچژکگۀی]{2,64}){0,2}$'
        OR jsonb_typeof(p->'category_ids') IS DISTINCT FROM 'array'
        THEN RETURN false; END IF;
      IF jsonb_array_length(p->'category_ids')<>1 THEN RETURN false; END IF;
      p:=(p-'title_spelling') || jsonb_build_object('schema_version','category-priority-1');
    END IF;
"""


def replace_once(before: str, after: str) -> None:
    definition = (
        op.get_bind()
        .execute(
            text(
                "SELECT pg_get_functiondef('platform.valid_category_ranking_plan(uuid,jsonb)'::regprocedure)"
            )
        )
        .scalar_one()
    )
    if definition.count(before) != 1:
        raise RuntimeError("Unexpected category ranking validation function")
    op.execute(definition.replace(before, after, 1))


def upgrade() -> None:
    replace_once(ANCHOR, CHECK + ANCHOR)


def downgrade() -> None:
    op.execute(
        "LOCK TABLE platform.search_request_lease,platform.indexed_search_session IN SHARE ROW EXCLUSIVE MODE"
    )
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.indexed_search_session
        WHERE contextual_policy_binding->'category_ranking'->>'schema_version'='category-priority-3')
        OR EXISTS(SELECT FROM platform.search_request_lease
        WHERE indexed_operation->'policy_binding'->'category_ranking'->>'schema_version'='category-priority-3')
        THEN RAISE EXCEPTION 'Drain category spelling contexts and leases before downgrade'; END IF;
    END $$""")
    replace_once(CHECK + ANCHOR, ANCHOR)
