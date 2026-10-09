"""Atomic admitted whole-scope snapshot authority transitions."""

from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.snapshot_publication (
      placement_bucket smallint NOT NULL, tenant_id text NOT NULL, source_id text NOT NULL,
      snapshot_id text NOT NULL, scope_id text NOT NULL, old_epoch bigint NOT NULL,
      new_epoch bigint NOT NULL CHECK(new_epoch=old_epoch+1), changed_count integer NOT NULL,
      published_count integer NOT NULL, committed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,source_id,snapshot_id),
      FOREIGN KEY(placement_bucket,tenant_id,source_id,snapshot_id)
        REFERENCES platform.snapshot ON DELETE CASCADE
    )""")
    op.execute("ALTER TABLE platform.snapshot_publication ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.snapshot_publication FORCE ROW LEVEL SECURITY")
    scope = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"
    op.execute(
        f"CREATE POLICY snapshot_publication_read ON platform.snapshot_publication FOR SELECT TO search_app USING ({scope})"
    )
    op.execute(
        f"CREATE POLICY snapshot_publication_insert ON platform.snapshot_publication FOR INSERT TO search_app WITH CHECK ({scope})"
    )
    op.execute("REVOKE ALL ON platform.snapshot_publication FROM PUBLIC,search_worker")
    op.execute("GRANT SELECT,INSERT ON platform.snapshot_publication TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.snapshot_publication)
      THEN RAISE EXCEPTION 'Atomic snapshot authority history must be retained'; END IF; END $$""")
    op.execute("DROP TABLE platform.snapshot_publication")
