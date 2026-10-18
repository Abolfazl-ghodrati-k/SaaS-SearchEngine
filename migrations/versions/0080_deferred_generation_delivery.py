"""Persist deferred-generation transport outcomes without cancelling rollback work."""

from alembic import op

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.kafka_event ADD COLUMN handling_outcome text
      NOT NULL DEFAULT 'legacy' CHECK(handling_outcome IN
        ('legacy','pending','completed','deferred_generation','dead_letter'))""")
    op.execute(
        "ALTER TABLE platform.kafka_event ALTER COLUMN handling_outcome SET DEFAULT 'pending'"
    )
    op.execute("GRANT UPDATE(handling_outcome) ON platform.kafka_event TO search_worker")
    op.execute("""CREATE INDEX kafka_event_deferred_generation ON platform.kafka_event
      (tenant_id,((intent->>'generation_id')::uuid),mutation_at,event_id)
      WHERE origin='index' AND handling_outcome='deferred_generation'""")
    op.execute("""CREATE FUNCTION platform.kafka_handling_outcome() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog,platform AS $$ BEGIN
        IF NEW.handled_at IS NULL THEN
          NEW.handling_outcome:=CASE WHEN NEW.failed_at IS NULL THEN 'pending' ELSE 'dead_letter' END;
        ELSIF NEW.handling_outcome<>'deferred_generation' THEN
          NEW.handling_outcome:='completed';
        END IF;
        RETURN NEW;
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.kafka_handling_outcome() FROM PUBLIC,search_app,search_worker"
    )
    op.execute("""CREATE TRIGGER kafka_handling_outcome BEFORE UPDATE ON platform.kafka_event
      FOR EACH ROW EXECUTE FUNCTION platform.kafka_handling_outcome()""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.kafka_event
      WHERE handling_outcome='deferred_generation') THEN
      RAISE EXCEPTION 'Retain deferred-generation transport wakeup evidence'; END IF; END $$""")
    op.execute("DROP TRIGGER kafka_handling_outcome ON platform.kafka_event")
    op.execute("DROP FUNCTION platform.kafka_handling_outcome()")
    op.execute("DROP INDEX platform.kafka_event_deferred_generation")
    op.execute("ALTER TABLE platform.kafka_event DROP COLUMN handling_outcome")
