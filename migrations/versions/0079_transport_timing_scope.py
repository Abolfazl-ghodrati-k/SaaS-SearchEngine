"""Keep historical capture-time imports out of current freshness qualification."""

from alembic import op

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Earlier backfill used capture time for some historical intents. Preserve
    # those rows but never count them as fresh commit-to-visibility samples.
    op.execute("""ALTER TABLE platform.kafka_event ADD COLUMN timing_origin text
      NOT NULL DEFAULT 'historical_or_unlinked' CHECK(timing_origin IN
        ('historical_or_unlinked','durable_intent_creation_before_commit'))""")
    op.execute("""ALTER TABLE platform.kafka_event ALTER COLUMN timing_origin
      SET DEFAULT 'durable_intent_creation_before_commit'""")
    op.execute("""CREATE FUNCTION platform.kafka_intent_timing_scope() RETURNS trigger
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE parent_scope text;
      BEGIN
        IF NEW.origin='index' THEN
          SELECT timing_origin INTO parent_scope FROM platform.kafka_event
            WHERE tenant_id=NEW.tenant_id AND origin='projection'
              AND intent_key=current_setting('app.projection_work_id',true);
          -- Lifecycle rebuilds have no ordinary mutation parent. Do not count
          -- them as fresh catalog mutations with an invented current origin.
          IF parent_scope IS NULL THEN parent_scope:='historical_or_unlinked'; END IF;
        ELSE
          SELECT timing_origin INTO parent_scope FROM platform.kafka_event
            WHERE tenant_id=NEW.tenant_id AND origin='fanout'
              AND intent_key=NEW.correlation_id;
        END IF;
        IF parent_scope='historical_or_unlinked' THEN
          NEW.timing_origin:='historical_or_unlinked';
        END IF;
        RETURN NEW;
      END $$""")
    op.execute("""REVOKE ALL ON FUNCTION platform.kafka_intent_timing_scope()
      FROM PUBLIC,search_app,search_worker""")
    op.execute("""CREATE TRIGGER kafka_timing_scope BEFORE INSERT ON platform.kafka_event
      FOR EACH ROW EXECUTE FUNCTION platform.kafka_intent_timing_scope()""")


def downgrade() -> None:
    op.execute("DROP TRIGGER kafka_timing_scope ON platform.kafka_event")
    op.execute("DROP FUNCTION platform.kafka_intent_timing_scope()")
    op.execute("ALTER TABLE platform.kafka_event DROP COLUMN timing_origin")
