"""Grant source-scoped diagnostic reads for generation rebuild evidence."""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

_SOURCE_JOB = """EXISTS (SELECT 1 FROM platform.generation_rebuild r
  WHERE r.placement_bucket={table}.placement_bucket AND r.tenant_id={table}.tenant_id
    AND r.generation_id={table}.generation_id
    AND r.requested_by_source_id=current_setting('app.source_id',true))"""


def upgrade() -> None:
    for table in ("generation_rebuild_item", "index_work", "index_progress"):
        predicate = _SOURCE_JOB.format(table=table)
        op.execute(
            f"CREATE POLICY {table}_generation_rebuild_diagnostics ON platform.{table} "
            f"FOR SELECT TO search_app USING ({predicate})"
        )
        op.execute(f"GRANT SELECT ON platform.{table} TO search_app")


def downgrade() -> None:
    for table in ("generation_rebuild_item", "index_work", "index_progress"):
        op.execute(f"DROP POLICY {table}_generation_rebuild_diagnostics ON platform.{table}")
        op.execute(f"REVOKE SELECT ON platform.{table} FROM search_app")
