"""Add reviewed text aliases through immutable policy/compiler version 1.1."""

from alembic import op

revision = "0092"
down_revision = "0091"
branch_labels = None
depends_on = None

TABLE = "platform.contextual_facet_policy_revision"
SCHEMA_CHECK = "contextual_facet_policy_revision_schema_version_check"
COMPILER_CHECK = "contextual_facet_policy_revision_compiler_version_check"
VERSION_CHECK = "contextual_facet_policy_reviewed_alias_versions_check"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {SCHEMA_CHECK}")
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {COMPILER_CHECK}")
    op.execute(f"""ALTER TABLE {TABLE} ADD CONSTRAINT {VERSION_CHECK}
      CHECK(schema_version IN ('1.0','1.1') AND compiler_version=schema_version
        AND bundle->>'compiler_version' IS NOT DISTINCT FROM compiler_version
        AND bundle->'normalized'->>'schema_version' IS NOT DISTINCT FROM schema_version)""")


def downgrade() -> None:
    op.execute(f"LOCK TABLE {TABLE} IN SHARE ROW EXCLUSIVE MODE")
    op.execute(f"""DO $$ BEGIN
      IF EXISTS(SELECT FROM {TABLE} WHERE schema_version<>'1.0' OR compiler_version<>'1.0')
        THEN RAISE EXCEPTION 'Remove reviewed alias policy revisions before downgrade'; END IF;
    END $$""")
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {VERSION_CHECK}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {SCHEMA_CHECK} CHECK(schema_version='1.0')")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {COMPILER_CHECK} CHECK(compiler_version='1.0')")
