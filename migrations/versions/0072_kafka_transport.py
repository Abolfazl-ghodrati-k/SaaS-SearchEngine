"""Atomic Kafka transport evidence over existing durable publication work."""

from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.kafka_event (
      tenant_id text NOT NULL REFERENCES platform.tenant(tenant_id) ON DELETE CASCADE,
      event_id uuid NOT NULL DEFAULT gen_random_uuid(),
      source_id text NOT NULL, origin text NOT NULL CHECK(origin IN ('projection','fanout','index')),
      intent_key text NOT NULL, entity_type text NOT NULL, entity_id text NOT NULL,
      canonical_revision bigint NOT NULL CHECK(canonical_revision>0),
      incarnation uuid NOT NULL, mutation_at timestamptz NOT NULL,
      correlation_id text NOT NULL, intent jsonb NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      delivered_at timestamptz, partition_id integer, offset_id bigint,
      delivery_attempts integer NOT NULL DEFAULT 0,
      processing_attempts integer NOT NULL DEFAULT 0,
      lease_token uuid, lease_until timestamptz,
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      handled_at timestamptz, searchable_at timestamptz, failed_at timestamptz, last_error text,
      PRIMARY KEY(tenant_id,event_id), UNIQUE(tenant_id,origin,intent_key),
      CHECK((lease_token IS NULL)=(lease_until IS NULL)),
      CHECK((partition_id IS NULL)=(offset_id IS NULL)),
      CHECK(delivered_at IS NULL OR (partition_id IS NOT NULL AND offset_id IS NOT NULL))
    )""")
    op.execute("ALTER TABLE platform.kafka_event ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.kafka_event FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY worker_scope ON platform.kafka_event TO search_worker
      USING(tenant_id=current_setting('app.tenant_id',true))
      WITH CHECK(tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("REVOKE ALL ON platform.kafka_event FROM PUBLIC,search_app")
    op.execute("""GRANT SELECT,UPDATE(delivered_at,partition_id,offset_id,delivery_attempts,
      lease_token,lease_until,next_attempt_at,handled_at,failed_at,last_error,processing_attempts,searchable_at)
      ON platform.kafka_event TO search_worker""")
    op.execute("""CREATE INDEX kafka_event_delivery ON platform.kafka_event
      (tenant_id,next_attempt_at,event_id) WHERE delivered_at IS NULL""")
    op.execute("""CREATE INDEX kafka_event_unhandled ON platform.kafka_event
      (tenant_id,mutation_at) WHERE handled_at IS NULL""")
    # The trigger owner is the existing schema administrator; runtime roles can
    # neither construct transport evidence nor modify its immutable identity.
    op.execute("""CREATE FUNCTION platform.capture_kafka_intent() RETURNS trigger
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE src text; typ text; ent text; rev bigint; inc uuid; stamp timestamptz;
        orig text; key text; correlation text; reference jsonb;
      BEGIN
        IF TG_OP='UPDATE' THEN
          IF OLD.state IN ('completed','superseded','cancelled','quarantined')
             AND NEW.state IN ('pending','retry_wait') THEN
            IF TG_TABLE_NAME LIKE 'outbox%' THEN
              orig:='projection'; key:=NEW.work_id::text;
            ELSIF TG_TABLE_NAME='catalog_fanout' THEN
              orig:='fanout'; key:=NEW.work_id::text;
            ELSE
              orig:='index'; key:=NEW.generation_id::text||':'||NEW.item_id||':'||NEW.projection_revision::text;
            END IF;
            UPDATE platform.kafka_event SET delivered_at=NULL,partition_id=NULL,offset_id=NULL,
              handled_at=NULL,searchable_at=NULL,failed_at=NULL,last_error=NULL,processing_attempts=0,
              next_attempt_at=clock_timestamp(),lease_token=NULL,lease_until=NULL
              WHERE tenant_id=NEW.tenant_id AND origin=orig AND intent_key=key;
          END IF;
          RETURN NEW;
        END IF;
        IF TG_TABLE_NAME LIKE 'outbox%' THEN
          orig:='projection'; src:=NEW.source_id; typ:='item'; ent:=NEW.item_id;
          rev:=NEW.target_head_revision; inc:=NEW.incarnation; stamp:=NEW.created_at;
          key:=NEW.work_id::text; correlation:=COALESCE(NEW.catalog_fanout_id::text,key);
          reference:=jsonb_build_object('work_id',key,'placement_bucket',NEW.placement_bucket);
          IF NEW.catalog_fanout_id IS NOT NULL THEN
            SELECT LEAST(stamp,e.mutation_at) INTO stamp FROM platform.kafka_event e
              WHERE e.tenant_id=NEW.tenant_id AND e.origin='fanout'
                AND e.intent_key=NEW.catalog_fanout_id::text;
            stamp:=COALESCE(stamp,NEW.created_at);
          END IF;
        ELSIF TG_TABLE_NAME='catalog_fanout' THEN
          orig:='fanout'; src:=NEW.source_id; typ:=NEW.entity_type; ent:=NEW.entity_id;
          key:=NEW.work_id::text; correlation:=NEW.root_work::text;
          SELECT c.head_revision,c.incarnation INTO rev,inc FROM platform.catalog_identity c
            WHERE c.tenant_id=NEW.tenant_id AND c.source_id=src AND c.entity_type=typ AND c.entity_id=ent;
          IF typ='item' THEN
            SELECT c.head_revision,c.incarnation INTO rev,inc FROM platform.canonical_item c
              WHERE c.tenant_id=NEW.tenant_id AND c.source_id=src AND c.item_id=ent;
          END IF;
          SELECT e.mutation_at INTO stamp FROM platform.kafka_event e
            WHERE e.tenant_id=NEW.tenant_id AND e.origin='fanout' AND e.intent_key=correlation;
          stamp:=COALESCE(stamp,clock_timestamp());
          reference:=jsonb_build_object('work_id',key);
        ELSE
          orig:='index'; typ:='item'; ent:=NEW.item_id;
          SELECT c.source_id INTO src FROM platform.canonical_item c
            WHERE c.tenant_id=NEW.tenant_id AND c.item_id=ent;
          rev:=NEW.canonical_revision; inc:=NEW.incarnation;
          key:=NEW.generation_id::text||':'||ent||':'||NEW.projection_revision::text;
          correlation:=NEW.generation_id::text;
          SELECT e.mutation_at INTO stamp FROM platform.kafka_event e
            WHERE e.tenant_id=NEW.tenant_id AND e.origin='projection'
              AND e.intent_key=current_setting('app.projection_work_id',true);
          stamp:=COALESCE(stamp,clock_timestamp());
          reference:=jsonb_build_object('generation_id',NEW.generation_id,
            'projection_revision',NEW.projection_revision,'placement_bucket',NEW.placement_bucket);
        END IF;
        IF rev IS NULL OR inc IS NULL OR src IS NULL THEN
          RAISE EXCEPTION 'Kafka intent has no canonical ownership';
        END IF;
        INSERT INTO platform.kafka_event(tenant_id,source_id,origin,intent_key,entity_type,entity_id,
          canonical_revision,incarnation,mutation_at,correlation_id,intent)
          VALUES(NEW.tenant_id,src,orig,key,typ,ent,rev,inc,stamp,correlation,reference)
          ON CONFLICT(tenant_id,origin,intent_key) DO NOTHING;
        RETURN NEW;
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.capture_kafka_intent() FROM PUBLIC,search_app,search_worker"
    )
    for table in ("outbox", "catalog_fanout", "index_work"):
        op.execute(f"""CREATE TRIGGER kafka_capture AFTER INSERT OR UPDATE OF state ON platform.{table}
          FOR EACH ROW EXECUTE FUNCTION platform.capture_kafka_intent()""")
    op.execute("""CREATE INDEX kafka_event_visibility ON platform.kafka_event(tenant_id,entity_id)
      WHERE origin='index' AND searchable_at IS NULL""")
    op.execute("""CREATE FUNCTION platform.kafka_searchable_progress() RETURNS trigger
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$ BEGIN
      UPDATE platform.kafka_event SET searchable_at=NEW.visible_at
        WHERE tenant_id=NEW.tenant_id AND entity_id=NEW.item_id AND origin='index'
          AND intent->>'generation_id'=NEW.generation_id::text
          AND (intent->>'projection_revision')::bigint<=NEW.projection_revision
          AND canonical_revision<=NEW.canonical_revision AND searchable_at IS NULL;
      RETURN NEW; END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.kafka_searchable_progress() FROM PUBLIC,search_app,search_worker"
    )
    op.execute("""CREATE TRIGGER kafka_visibility AFTER INSERT OR UPDATE ON platform.visibility_progress
      FOR EACH ROW EXECUTE FUNCTION platform.kafka_searchable_progress()""")
    # Retained intents are the authoritative replay source. Re-insert trigger
    # events without rewriting historical queue state or publication receipts.
    op.execute("""INSERT INTO platform.kafka_event(tenant_id,source_id,origin,intent_key,entity_type,
      entity_id,canonical_revision,incarnation,mutation_at,correlation_id,intent,handled_at)
      SELECT tenant_id,source_id,'projection',work_id::text,'item',item_id,target_head_revision,
        incarnation,created_at,work_id::text,
        jsonb_build_object('work_id',work_id,'placement_bucket',placement_bucket),
        CASE WHEN state IN ('completed','superseded') THEN clock_timestamp() END
      FROM platform.outbox ON CONFLICT DO NOTHING""")
    op.execute("""INSERT INTO platform.kafka_event(tenant_id,source_id,origin,intent_key,entity_type,
      entity_id,canonical_revision,incarnation,mutation_at,correlation_id,intent,handled_at)
      SELECT f.tenant_id,f.source_id,'fanout',f.work_id::text,f.entity_type,f.entity_id,
        COALESCE(c.head_revision,i.head_revision),COALESCE(c.incarnation,i.incarnation),
        clock_timestamp(),f.root_work::text,jsonb_build_object('work_id',f.work_id),
        CASE WHEN f.state='completed' THEN clock_timestamp() END
      FROM platform.catalog_fanout f LEFT JOIN platform.catalog_identity c
        ON c.tenant_id=f.tenant_id AND c.source_id=f.source_id
        AND c.entity_type=f.entity_type AND c.entity_id=f.entity_id
      LEFT JOIN platform.canonical_item i ON f.entity_type='item'
        AND i.tenant_id=f.tenant_id AND i.source_id=f.source_id AND i.item_id=f.entity_id
      WHERE COALESCE(c.head_revision,i.head_revision) IS NOT NULL ON CONFLICT DO NOTHING""")
    op.execute("""INSERT INTO platform.kafka_event(tenant_id,source_id,origin,intent_key,entity_type,
      entity_id,canonical_revision,incarnation,mutation_at,correlation_id,intent,handled_at)
      SELECT w.tenant_id,c.source_id,'index',w.generation_id::text||':'||w.item_id||':'||w.projection_revision::text,
        'item',w.item_id,w.canonical_revision,w.incarnation,clock_timestamp(),w.generation_id::text,
        jsonb_build_object('generation_id',w.generation_id,'projection_revision',w.projection_revision,
          'placement_bucket',w.placement_bucket),
        CASE WHEN w.state IN ('completed','superseded') THEN clock_timestamp() END
      FROM platform.index_work w JOIN platform.canonical_item c
        ON c.tenant_id=w.tenant_id AND c.item_id=w.item_id ON CONFLICT DO NOTHING""")


def downgrade() -> None:
    for table in ("outbox", "catalog_fanout", "index_work"):
        op.execute(f"DROP TRIGGER kafka_capture ON platform.{table}")
    op.execute("DROP TRIGGER IF EXISTS kafka_visibility ON platform.visibility_progress")
    op.execute("DROP FUNCTION IF EXISTS platform.kafka_searchable_progress()")
    op.execute("DROP FUNCTION platform.capture_kafka_intent()")
    op.execute("DROP TABLE platform.kafka_event")
