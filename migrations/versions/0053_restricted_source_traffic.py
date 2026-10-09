"""Explicit operator-controlled source admission for restricted rollout."""

from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.source_search_policy(
      tenant_id text NOT NULL,source_id text NOT NULL,admitted boolean NOT NULL,reason text NOT NULL CHECK(length(reason)<=256),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),PRIMARY KEY(tenant_id,source_id),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE)""")
    op.execute("ALTER TABLE platform.source_search_policy ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.source_search_policy FORCE ROW LEVEL SECURITY")
    scope = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"
    op.execute(
        f"CREATE POLICY owned ON platform.source_search_policy TO search_app USING({scope}) WITH CHECK({scope})"
    )
    op.execute("REVOKE ALL ON platform.source_search_policy FROM PUBLIC,search_app,search_worker")
    op.execute("GRANT SELECT ON platform.source_search_policy TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.source_search_policy)
      THEN RAISE EXCEPTION 'Retain restricted traffic policy'; END IF; END $$""")
    op.execute("DROP TABLE platform.source_search_policy")
