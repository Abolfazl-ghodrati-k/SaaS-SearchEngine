"""Pin an optional category choice to the validated meaning plan in a V2 session."""

from alembic import op
from sqlalchemy import text

revision = "0113"
down_revision = "0112"
branch_labels = None
depends_on = None

SIGNATURE = "platform.validate_contextual_operation(uuid,jsonb)"
KEYS = "'q','filters','sort','size','grouping','currency','amount_scale','category_scopes','profile_id','facet_groups','explore_facets','protected_identifiers','suggest_corrections','text_mode'"
OLD = f"OR request-ARRAY[{KEYS}]<>'{{}}'::jsonb"
NEW = f"OR request-ARRAY[{KEYS},'category_choice']<>'{{}}'::jsonb"
ANCHOR = "    scopes:=request->'category_scopes';"
CHECK = """    IF request ? 'category_choice' AND (
      jsonb_typeof(request->'category_choice') IS DISTINCT FROM 'string'
      OR binding->'category_ranking'->>'schema_version' IS DISTINCT FROM 'category-meanings-1'
      OR (binding->'category_ranking'->'category_ids' ? (request->>'category_choice')) IS NOT TRUE)
      THEN RETURN false; END IF;
"""


def replace_definition(keys: str, replacement: str, before: str, after: str) -> None:
    definition = (
        op.get_bind()
        .execute(
            text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
            {"signature": SIGNATURE},
        )
        .scalar_one()
    )
    if definition.count(keys) != 1 or definition.count(before) != 1:
        raise RuntimeError("Unexpected contextual choice validator")
    op.execute(definition.replace(keys, replacement, 1).replace(before, after, 1))


def upgrade() -> None:
    replace_definition(OLD, NEW, ANCHOR, CHECK + ANCHOR)


def downgrade() -> None:
    op.execute(
        "LOCK TABLE platform.search_request_lease,platform.indexed_search_session IN SHARE ROW EXCLUSIVE MODE"
    )
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.indexed_search_session WHERE contextual_request ? 'category_choice')
        OR EXISTS(SELECT FROM platform.search_request_lease
          WHERE indexed_operation->'normalized' ? 'category_choice')
        THEN RAISE EXCEPTION 'Drain category choice sessions and leases before downgrade'; END IF;
    END $$""")
    replace_definition(NEW, OLD, CHECK + ANCHOR, ANCHOR)
