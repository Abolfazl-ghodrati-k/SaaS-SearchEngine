"""Distinguish historical completion from an unfinished transport backlog."""

from alembic import op

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Completed source history remains retained. It needs neither invented
    # broker offsets nor a costly no-op republish before current work can run.
    op.execute("DROP INDEX platform.kafka_event_delivery")
    op.execute("""CREATE INDEX kafka_event_delivery ON platform.kafka_event
      (tenant_id,next_attempt_at,event_id)
      WHERE delivered_at IS NULL AND handled_at IS NULL AND failed_at IS NULL""")
    op.execute("""CREATE OR REPLACE FUNCTION platform.kafka_searchable_progress() RETURNS trigger
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$ BEGIN
      UPDATE platform.kafka_event SET searchable_at=NEW.visible_at
        WHERE tenant_id=NEW.tenant_id AND entity_id=NEW.item_id AND origin='index'
          AND incarnation=NEW.incarnation
          AND intent->>'generation_id'=NEW.generation_id::text
          AND (intent->>'projection_revision')::bigint<=NEW.projection_revision
          AND canonical_revision<=NEW.canonical_revision AND searchable_at IS NULL;
      RETURN NEW; END $$""")
    # Import actual retained visibility proof. Never infer visibility from a
    # completed delivery/index state, or apply it across delete/recreate IDs.
    op.execute("""UPDATE platform.kafka_event e SET searchable_at=v.visible_at
      FROM platform.visibility_progress v
      WHERE e.origin='index' AND e.searchable_at IS NULL AND e.tenant_id=v.tenant_id
        AND (e.intent->>'placement_bucket')::smallint=v.placement_bucket
        AND e.entity_id=v.item_id AND e.incarnation=v.incarnation
        AND e.intent->>'generation_id'=v.generation_id::text
        AND (e.intent->>'projection_revision')::bigint<=v.projection_revision
        AND e.canonical_revision<=v.canonical_revision""")


def downgrade() -> None:
    # Retain imported factual evidence and the stricter incarnation check.
    op.execute("DROP INDEX platform.kafka_event_delivery")
    op.execute("""CREATE INDEX kafka_event_delivery ON platform.kafka_event
      (tenant_id,next_attempt_at,event_id) WHERE delivered_at IS NULL""")
