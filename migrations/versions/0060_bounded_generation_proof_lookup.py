"""Keep catch-up proofs linear when newly rebuilt progress statistics are stale."""

from alembic import op
from sqlalchemy import text

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None

OLD = """LEFT JOIN platform.index_progress p
                USING (placement_bucket,tenant_id,generation_id,item_id)"""
NEW = """LEFT JOIN LATERAL (SELECT p.* FROM platform.index_progress p
                WHERE (p.placement_bucket,p.tenant_id,p.generation_id,p.item_id)=
                  (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
                LIMIT 1) p ON true"""


def _replace(before: str, after: str) -> None:
    connection = op.get_bind()
    definition = connection.execute(
        text("SELECT pg_get_functiondef('platform.guard_plan_generation_catchup()'::regprocedure)")
    ).scalar_one()
    if definition.count(before) != 1:
        raise RuntimeError("Unexpected catch-up completion guard definition")
    # CREATE OR REPLACE preserves ownership, invoker mode, privileges and the
    # trigger attachment. The progress primary key makes LIMIT 1 lossless.
    connection.execute(text(definition.replace(before, after)))


def upgrade() -> None:
    _replace(OLD, NEW)


def downgrade() -> None:
    _replace(NEW, OLD)
