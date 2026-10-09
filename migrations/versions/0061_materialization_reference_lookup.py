"""Index the exact materialization foreign-key prefix across generations."""

from alembic import op

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing primary keys place generation before item. A materialization FK
    # check knows the item, but not a generation. These nonunique indexes also
    # avoid scanning every generation's stale work when a single root changes.
    for table in ("index_progress", "index_work"):
        op.execute(
            f"CREATE INDEX {table}_materialization_lookup ON platform.{table} "
            "(placement_bucket,tenant_id,item_id)"
        )


def downgrade() -> None:
    for table in ("index_work", "index_progress"):
        op.execute(f"DROP INDEX platform.{table}_materialization_lookup")
