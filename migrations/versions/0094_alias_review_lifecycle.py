"""Persist suggestion review decisions and bind immutable alias restorations."""

from alembic import op

revision = "0094"
down_revision = "0093"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.contextual_facet_policy_revision
      ADD COLUMN restored_from_revision bigint,
      ADD CONSTRAINT alias_restore_precedes_revision
        CHECK(restored_from_revision IS NULL OR restored_from_revision<revision),
      ADD CONSTRAINT alias_restore_source_revision
        FOREIGN KEY(tenant_id,compilation_id,restored_from_revision)
        REFERENCES platform.contextual_facet_policy_revision(tenant_id,compilation_id,revision)""")
    op.execute("""CREATE TABLE platform.alias_suggestion_decision (
      tenant_id text NOT NULL REFERENCES platform.tenant ON DELETE CASCADE,
      suggestion_id text NOT NULL CHECK(suggestion_id ~ '^[a-z][a-z0-9_]{0,63}$'),
      compilation_id text NOT NULL,
      decision text NOT NULL CHECK(decision IN ('dismissed','pending')),
      principal_id text NOT NULL,source_id text NOT NULL,
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,suggestion_id),
      FOREIGN KEY(tenant_id,compilation_id) REFERENCES platform.lexical_registry_compilation
        ON DELETE CASCADE)""")
    op.execute("ALTER TABLE platform.alias_suggestion_decision ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.alias_suggestion_decision FORCE ROW LEVEL SECURITY")
    op.execute(
        "REVOKE ALL ON platform.alias_suggestion_decision FROM PUBLIC,search_app,search_worker"
    )
    op.execute(
        "GRANT SELECT,INSERT,UPDATE,DELETE ON platform.alias_suggestion_decision TO search_app"
    )
    op.execute("""CREATE POLICY tenant ON platform.alias_suggestion_decision TO search_app
      USING(tenant_id=current_setting('app.tenant_id',true))
      WITH CHECK(tenant_id=current_setting('app.tenant_id',true))""")


def downgrade() -> None:
    op.execute("LOCK TABLE platform.alias_suggestion_decision IN SHARE ROW EXCLUSIVE MODE")
    op.execute("LOCK TABLE platform.contextual_facet_policy_revision IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.alias_suggestion_decision) OR EXISTS(
        SELECT FROM platform.contextual_facet_policy_revision WHERE restored_from_revision IS NOT NULL)
      THEN RAISE EXCEPTION 'Preserve alias review lifecycle history before downgrade'; END IF;
    END $$""")
    op.execute("DROP TABLE platform.alias_suggestion_decision")
    op.execute("""ALTER TABLE platform.contextual_facet_policy_revision
      DROP CONSTRAINT alias_restore_source_revision,
      DROP CONSTRAINT alias_restore_precedes_revision,
      DROP COLUMN restored_from_revision""")
