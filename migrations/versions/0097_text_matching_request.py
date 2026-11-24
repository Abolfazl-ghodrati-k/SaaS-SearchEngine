"""Optional text matching mode in the existing pinned contextual request."""

from alembic import op
from sqlalchemy import text

revision = "0097"
down_revision = "0096"
branch_labels = None
depends_on = None

SIGNATURE = "platform.validate_contextual_operation(uuid,jsonb)"
KEYS = "'q','filters','sort','size','grouping','currency','amount_scale','category_scopes','profile_id','facet_groups','explore_facets','protected_identifiers','suggest_corrections'"
CLOSED_KEYS = f"OR request-ARRAY[{KEYS}]<>'{{}}'::jsonb"
ANCHOR = "    scopes:=request->'category_scopes';"
VALIDATE_MODE = """    IF request ? 'text_mode' AND (
      jsonb_typeof(request->'text_mode') IS DISTINCT FROM 'string'
      OR request->>'text_mode' NOT IN ('any_words','all_words','phrase','last_prefix','fuzzy'))
      THEN RETURN false; END IF;
"""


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
        raise RuntimeError("Unexpected contextual validator; review before text mode upgrade")
    op.execute("""CREATE TABLE platform.text_matching_previous_function(
      signature text PRIMARY KEY,definition text NOT NULL)""")
    op.execute("""REVOKE ALL ON platform.text_matching_previous_function
      FROM PUBLIC,search_app,search_worker""")
    op.get_bind().execute(
        text("INSERT INTO platform.text_matching_previous_function VALUES(:signature,:source)"),
        {"signature": SIGNATURE, "source": source},
    )
    extended = source.replace(
        CLOSED_KEYS,
        f"OR request-ARRAY[{KEYS},'text_mode']<>'{{}}'::jsonb",
        1,
    ).replace(ANCHOR, VALIDATE_MODE + ANCHOR, 1)
    # CREATE OR REPLACE preserves the authority's ACL, invoker and search_path.
    op.execute(extended)


def downgrade() -> None:
    op.execute("""LOCK TABLE platform.search_request_lease,platform.indexed_search_session
      IN SHARE ROW EXCLUSIVE MODE""")
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.indexed_search_session
        WHERE contextual_request ? 'text_mode')
        OR EXISTS(SELECT FROM platform.search_request_lease
          WHERE indexed_operation->'normalized' ? 'text_mode') THEN
        RAISE EXCEPTION 'Drain text matching sessions and leases before downgrade';
      END IF;
    END $$""")
    source = str(
        op.get_bind()
        .execute(
            text(
                "SELECT definition FROM platform.text_matching_previous_function WHERE signature=:signature"
            ),
            {"signature": SIGNATURE},
        )
        .scalar_one()
    )
    op.execute(source)
    op.execute("DROP TABLE platform.text_matching_previous_function")
