"""Optional exact identity selectors within the pinned contextual request contract."""

from alembic import op
from sqlalchemy import text

revision = "0091"
down_revision = "0090"
branch_labels = None
depends_on = None

SIGNATURE = "platform.validate_contextual_operation(uuid,jsonb)"
KEYS = "'q','filters','sort','size','grouping','currency','amount_scale','category_scopes','profile_id','facet_groups','explore_facets'"
CLOSED_KEYS = f"OR request-ARRAY[{KEYS}]<>'{{}}'::jsonb"
ANCHOR = "    scopes:=request->'category_scopes';"

# Empty selectors are accepted defensively, although the application omits them.
# Resolve names against the same immutable compilation as the policy/generation.
VALIDATE_IDENTIFIERS = """    IF request ? 'protected_identifiers' THEN
      IF jsonb_typeof(request->'protected_identifiers') IS DISTINCT FROM 'array'
        OR jsonb_array_length(request->'protected_identifiers')>8 THEN RETURN false; END IF;
      IF (SELECT count(*) FROM jsonb_array_elements(request->'protected_identifiers')) <>
        (SELECT count(DISTINCT value->>'field') FROM jsonb_array_elements(request->'protected_identifiers'))
        THEN RETURN false; END IF;
      FOR entry IN SELECT value FROM jsonb_array_elements(request->'protected_identifiers') LOOP
        IF jsonb_typeof(entry) IS DISTINCT FROM 'object' OR NOT(entry ?& ARRAY['field','value'])
          OR entry-ARRAY['field','value']<>'{}'::jsonb
          OR jsonb_typeof(entry->'field') IS DISTINCT FROM 'string'
          OR (entry->>'field') !~ '^[a-z][a-z0-9_]{0,63}$'
          OR jsonb_typeof(entry->'value') IS DISTINCT FROM 'string'
          OR length(entry->>'value') NOT BETWEEN 1 AND 128
          OR EXISTS(SELECT FROM generate_series(1,length(entry->>'value')) p
            WHERE ascii(substr(entry->>'value',p,1)) BETWEEN 0 AND 31
              OR ascii(substr(entry->>'value',p,1))=127)
          THEN RETURN false; END IF;
        SELECT value INTO descriptor FROM platform.lexical_registry_compilation c,
          jsonb_array_elements(c.compiled_artifact->'registry_fields')
          WHERE c.tenant_id=policy.tenant_id AND c.compilation_id=policy.compilation_id
            AND value->>'name'=entry->>'field';
        IF descriptor IS NULL OR descriptor->>'indexed_type' IS DISTINCT FROM 'keyword'
          OR COALESCE(descriptor->>'path','') NOT IN ('item_id','identifiers','model_id')
          OR COALESCE(descriptor->>'lexical_mode','') NOT IN ('exact','disabled')
          OR (descriptor->'searchable' IS DISTINCT FROM 'true'::jsonb
            AND descriptor->'filterable' IS DISTINCT FROM 'true'::jsonb)
          THEN RETURN false; END IF;
      END LOOP;
    END IF;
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
    # Fail closed if the installed authority differs from the reviewed extension points.
    if source.count(CLOSED_KEYS) != 1 or source.count(ANCHOR) != 1:
        raise RuntimeError("Unexpected contextual validator; review before identity upgrade")
    op.execute("""CREATE TABLE platform.protected_identifier_previous_function(
      signature text PRIMARY KEY,definition text NOT NULL)""")
    op.execute("""REVOKE ALL ON platform.protected_identifier_previous_function
      FROM PUBLIC,search_app,search_worker""")
    op.get_bind().execute(
        text(
            "INSERT INTO platform.protected_identifier_previous_function VALUES(:signature,:source)"
        ),
        {"signature": SIGNATURE, "source": source},
    )
    extended = source.replace(
        CLOSED_KEYS,
        f"OR request-ARRAY[{KEYS},'protected_identifiers']<>'{{}}'::jsonb",
        1,
    ).replace(ANCHOR, VALIDATE_IDENTIFIERS + ANCHOR, 1)
    # pg_get_functiondef emits CREATE OR REPLACE and preserves SECURITY INVOKER,
    # search_path and the existing function ACL rather than resetting privileges.
    op.execute(extended)


def downgrade() -> None:
    op.execute("""LOCK TABLE platform.search_request_lease,platform.indexed_search_session
      IN SHARE ROW EXCLUSIVE MODE""")
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.indexed_search_session
        WHERE contextual_request ? 'protected_identifiers')
        OR EXISTS(SELECT FROM platform.search_request_lease
          WHERE indexed_operation->'normalized' ? 'protected_identifiers') THEN
        RAISE EXCEPTION 'Drain protected identifier sessions and leases before downgrade';
      END IF;
    END $$""")
    source = str(
        op.get_bind()
        .execute(
            text(
                "SELECT definition FROM platform.protected_identifier_previous_function WHERE signature=:signature"
            ),
            {"signature": SIGNATURE},
        )
        .scalar_one()
    )
    op.execute(source)
    op.execute("DROP TABLE platform.protected_identifier_previous_function")
