"""Persistent transport counters and conservative, bounded evidence retention."""

from alembic import op

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.kafka_operational_totals (
      tenant_id text PRIMARY KEY REFERENCES platform.tenant(tenant_id) ON DELETE CASCADE,
      delivery_failures bigint NOT NULL DEFAULT 0,
      processing_failures bigint NOT NULL DEFAULT 0,
      visibility_observations bigint NOT NULL DEFAULT 0,
      replay_requests bigint NOT NULL DEFAULT 0,
      replay_recoveries bigint NOT NULL DEFAULT 0,
      retained_events_deleted bigint NOT NULL DEFAULT 0,
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
    op.execute("ALTER TABLE platform.kafka_operational_totals ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.kafka_operational_totals FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY worker_scope ON platform.kafka_operational_totals TO search_worker
      USING(tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("REVOKE ALL ON platform.kafka_operational_totals FROM PUBLIC,search_app")
    op.execute("GRANT SELECT ON platform.kafka_operational_totals TO search_worker")
    op.execute(
        "ALTER TABLE platform.kafka_event ADD COLUMN replay_count integer NOT NULL DEFAULT 0, ADD COLUMN replay_pending boolean NOT NULL DEFAULT false"
    )
    op.execute("""CREATE FUNCTION platform.kafka_count_progress() RETURNS trigger
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE delivery bigint:=0; failure bigint:=0; visibility bigint:=0;
        replay bigint:=0; recovery bigint:=0;
      BEGIN
        delivery:=CASE WHEN OLD.lease_token IS NOT NULL AND NEW.lease_token IS NULL
          AND NEW.delivered_at IS NULL AND NEW.last_error='KAFKA_DELIVERY_FAILED' THEN 1 ELSE 0 END;
        failure:=CASE WHEN NEW.failed_at IS NOT NULL AND NEW.failed_at IS DISTINCT FROM OLD.failed_at
          THEN 1 ELSE 0 END;
        visibility:=CASE WHEN NEW.searchable_at IS NOT NULL AND OLD.searchable_at IS NULL
          THEN 1 ELSE 0 END;
        replay:=CASE WHEN NEW.failed_at IS NULL AND OLD.failed_at IS NOT NULL
          AND NEW.handled_at IS NULL THEN 1 ELSE 0 END;
        NEW.replay_count:=OLD.replay_count+replay;
        NEW.replay_pending:=OLD.replay_pending OR replay>0;
        recovery:=CASE WHEN NEW.handled_at IS NOT NULL AND OLD.handled_at IS NULL
          AND OLD.replay_pending THEN 1 ELSE 0 END;
        IF recovery>0 THEN NEW.replay_pending:=false; END IF;
        IF delivery+failure+visibility+replay+recovery>0 THEN
          INSERT INTO platform.kafka_operational_totals(tenant_id,delivery_failures,processing_failures,
            visibility_observations,replay_requests,replay_recoveries)
            VALUES(NEW.tenant_id,delivery,failure,visibility,replay,recovery)
          ON CONFLICT(tenant_id) DO UPDATE SET
            delivery_failures=kafka_operational_totals.delivery_failures+delivery,
            processing_failures=kafka_operational_totals.processing_failures+failure,
            visibility_observations=kafka_operational_totals.visibility_observations+visibility,
            replay_requests=kafka_operational_totals.replay_requests+replay,
            replay_recoveries=kafka_operational_totals.replay_recoveries+recovery,
            updated_at=clock_timestamp();
        END IF;
        RETURN NEW;
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.kafka_count_progress() FROM PUBLIC,search_app,search_worker"
    )
    op.execute("""CREATE TRIGGER kafka_operational_progress BEFORE UPDATE ON platform.kafka_event
      FOR EACH ROW EXECUTE FUNCTION platform.kafka_count_progress()""")
    # Historical totals are a lower bound: overwritten failures cannot be recreated.
    op.execute("""INSERT INTO platform.kafka_operational_totals(tenant_id,processing_failures,
      visibility_observations) SELECT tenant_id,count(*) FILTER(WHERE failed_at IS NOT NULL),
      count(*) FILTER(WHERE searchable_at IS NOT NULL) FROM platform.kafka_event GROUP BY tenant_id""")
    op.execute("""CREATE FUNCTION platform.prune_kafka_evidence(p_tenant text,p_before timestamptz,
      p_limit integer,p_watermarks jsonb) RETURNS integer
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE removed integer;
      BEGIN
        IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)
          OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 OR p_before IS NULL
          OR p_before>clock_timestamp()-interval '7 days'
          OR jsonb_typeof(p_watermarks) IS DISTINCT FROM 'array'
          OR jsonb_array_length(p_watermarks)>64 THEN
          RAISE EXCEPTION 'INVALID_KAFKA_RETENTION_SCOPE';
        END IF;
        WITH bounds AS (SELECT * FROM jsonb_to_recordset(p_watermarks)
          AS x(partition_id integer,low_offset bigint,committed_offset bigint)),
        candidates AS (
          SELECT e.event_id FROM platform.kafka_event e WHERE e.tenant_id=p_tenant
            AND e.origin='index' AND e.delivered_at IS NOT NULL AND e.handled_at IS NOT NULL
            AND e.searchable_at IS NOT NULL AND e.failed_at IS NULL AND e.last_error IS NULL
            AND e.lease_token IS NULL AND GREATEST(e.created_at,e.delivered_at,e.handled_at,
              e.searchable_at)<p_before
            AND EXISTS(SELECT FROM bounds b WHERE b.partition_id=e.partition_id
              AND b.low_offset>e.offset_id AND b.committed_offset>e.offset_id)
            -- Keep replay identity as long as original source work can be reset.
            AND NOT EXISTS(SELECT FROM platform.index_work w WHERE w.tenant_id=e.tenant_id
              AND w.generation_id::text=e.intent->>'generation_id' AND w.item_id=e.entity_id
              AND w.projection_revision::text=e.intent->>'projection_revision')
          ORDER BY e.created_at,e.event_id LIMIT p_limit FOR UPDATE OF e SKIP LOCKED),
        deleted AS (DELETE FROM platform.kafka_event e USING candidates c
          WHERE e.tenant_id=p_tenant AND e.event_id=c.event_id RETURNING 1)
        SELECT count(*) INTO removed FROM deleted;
        IF removed>0 THEN
          INSERT INTO platform.kafka_operational_totals(tenant_id,retained_events_deleted)
            VALUES(p_tenant,removed) ON CONFLICT(tenant_id) DO UPDATE SET
            retained_events_deleted=kafka_operational_totals.retained_events_deleted+removed,
            updated_at=clock_timestamp();
        END IF;
        RETURN removed;
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.prune_kafka_evidence(text,timestamptz,integer,jsonb) FROM PUBLIC,search_app"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.prune_kafka_evidence(text,timestamptz,integer,jsonb) TO search_worker"
    )


def downgrade() -> None:
    # Rollups and replay audit counters are durable operational history.
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.kafka_operational_totals WHERE
      delivery_failures+processing_failures+visibility_observations+replay_requests+
      replay_recoveries+retained_events_deleted>0) THEN
      RAISE EXCEPTION 'KAFKA_OPERATIONAL_HISTORY_REQUIRES_RETENTION'; END IF; END $$""")
    op.execute("DROP FUNCTION platform.prune_kafka_evidence(text,timestamptz,integer,jsonb)")
    op.execute("DROP TRIGGER kafka_operational_progress ON platform.kafka_event")
    op.execute("DROP FUNCTION platform.kafka_count_progress()")
    op.execute(
        "ALTER TABLE platform.kafka_event DROP COLUMN replay_count, DROP COLUMN replay_pending"
    )
    op.execute("DROP TABLE platform.kafka_operational_totals")
