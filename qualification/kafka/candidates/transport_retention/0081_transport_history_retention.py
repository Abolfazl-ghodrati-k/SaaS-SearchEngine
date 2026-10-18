"""Compact completed transport history while retaining immutable source replay identity."""

from alembic import op

revision = "0081"
down_revision = "0080"
branch_labels = None
depends_on = None

SEED = """jsonb_build_array(1,e.event_id,e.source_id,e.canonical_revision,e.incarnation,
  to_char(e.mutation_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),e.correlation_id,e.timing_origin,
  to_char(e.created_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))"""
ELIGIBLE = """e.tenant_id=p_tenant AND e.handled_at IS NOT NULL AND e.failed_at IS NULL
  AND e.handling_outcome IN ('legacy','completed') AND NOT e.replay_pending
  AND GREATEST(e.created_at,e.mutation_at,e.delivered_at,e.handled_at,e.searchable_at,e.lease_until,e.next_attempt_at)<p_before
  AND (e.lease_until IS NULL OR e.lease_until<=clock_timestamp())
  AND (e.delivered_at IS NULL OR EXISTS(SELECT FROM jsonb_to_recordset(p_watermarks)
    AS b(partition_id integer,low_offset bigint,committed_offset bigint)
    WHERE b.partition_id=e.partition_id AND b.low_offset>e.offset_id AND b.committed_offset>e.offset_id))"""


# Retain unproved current-generation visibility without letting those oldest
# obligations consume every candidate slot and starve unrelated completed work.
VISIBILITY_WAIT = """e.origin='index' AND e.searchable_at IS NULL
  AND EXISTS(SELECT FROM platform.search_generation g JOIN platform.canonical_item c
    ON c.tenant_id=g.tenant_id AND c.placement_bucket=g.placement_bucket
    WHERE g.tenant_id=p_tenant AND g.generation_id=(e.intent->>'generation_id')::uuid
      AND g.state IN ('building','active') AND c.item_id=e.entity_id AND c.incarnation=e.incarnation)
  AND NOT EXISTS(SELECT FROM platform.index_work w
    WHERE w.tenant_id=p_tenant AND w.placement_bucket=(e.intent->>'placement_bucket')::smallint
      AND w.generation_id=(e.intent->>'generation_id')::uuid AND w.item_id=e.entity_id
      AND w.projection_revision=(e.intent->>'projection_revision')::bigint
      AND w.state IN ('superseded','cancelled'))"""


def upgrade() -> None:
    for table in ("outbox", "catalog_fanout", "index_work"):
        op.execute(f"""ALTER TABLE platform.{table} ADD COLUMN kafka_replay_seed jsonb
          CHECK(kafka_replay_seed IS NULL OR (jsonb_typeof(kafka_replay_seed)='array'
            AND jsonb_array_length(kafka_replay_seed)=9 AND kafka_replay_seed->>0='1'
            AND octet_length(kafka_replay_seed::text)<=2048))""")
    op.execute("""CREATE FUNCTION platform.kafka_seed_immutable() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog,platform AS $$ BEGIN
        IF TG_OP='INSERT' THEN
          IF NEW.kafka_replay_seed IS NOT NULL THEN
            RAISE EXCEPTION 'KAFKA_REPLAY_SEED_MUST_BE_CAPTURED'; END IF;
          RETURN NEW;
        END IF;
        IF OLD.kafka_replay_seed IS NOT NULL AND NEW.kafka_replay_seed IS DISTINCT FROM OLD.kafka_replay_seed
          THEN RAISE EXCEPTION 'KAFKA_REPLAY_SEED_IMMUTABLE'; END IF;
        IF OLD.kafka_replay_seed IS NULL AND NEW.kafka_replay_seed IS NOT NULL
          AND current_user<>(SELECT pg_get_userbyid(relowner) FROM pg_class
            WHERE oid='platform.kafka_event'::regclass) THEN
          RAISE EXCEPTION 'KAFKA_REPLAY_SEED_OWNER_REQUIRED'; END IF;
        RETURN NEW;
      END $$""")
    op.execute(f"""CREATE FUNCTION platform.kafka_seed_source() RETURNS trigger
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE seed jsonb;
      BEGIN
        seed:={SEED.replace("e.", "NEW.")};
        IF NEW.origin='projection' THEN
          UPDATE platform.outbox SET kafka_replay_seed=seed WHERE tenant_id=NEW.tenant_id
            AND placement_bucket=(NEW.intent->>'placement_bucket')::smallint
            AND work_id=(NEW.intent->>'work_id')::uuid AND kafka_replay_seed IS NULL;
        ELSIF NEW.origin='fanout' THEN
          UPDATE platform.catalog_fanout SET kafka_replay_seed=seed WHERE tenant_id=NEW.tenant_id
            AND work_id=(NEW.intent->>'work_id')::uuid AND kafka_replay_seed IS NULL;
        ELSE
          UPDATE platform.index_work SET kafka_replay_seed=seed WHERE tenant_id=NEW.tenant_id
            AND placement_bucket=(NEW.intent->>'placement_bucket')::smallint
            AND generation_id=(NEW.intent->>'generation_id')::uuid AND item_id=NEW.entity_id
            AND projection_revision=(NEW.intent->>'projection_revision')::bigint AND kafka_replay_seed IS NULL;
        END IF;
        RETURN NEW;
      END $$""")
    op.execute("""CREATE FUNCTION platform.kafka_restore_source() RETURNS trigger
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE seed jsonb:=NEW.kafka_replay_seed; orig text; key text; typ text; ent text; reference jsonb;
      BEGIN
        IF seed IS NULL OR NOT(OLD.state IN ('completed','superseded','cancelled','quarantined')
          AND NEW.state IN ('pending','retry_wait')) THEN RETURN NEW; END IF;
        IF TG_TABLE_NAME LIKE 'outbox%' THEN
          orig:='projection'; key:=NEW.work_id::text; typ:='item'; ent:=NEW.item_id;
          reference:=jsonb_build_object('work_id',key,'placement_bucket',NEW.placement_bucket);
        ELSIF TG_TABLE_NAME='catalog_fanout' THEN
          orig:='fanout'; key:=NEW.work_id::text; typ:=NEW.entity_type; ent:=NEW.entity_id;
          reference:=jsonb_build_object('work_id',key);
        ELSE
          orig:='index'; key:=NEW.generation_id::text||':'||NEW.item_id||':'||NEW.projection_revision::text;
          typ:='item'; ent:=NEW.item_id;
          reference:=jsonb_build_object('generation_id',NEW.generation_id,
            'projection_revision',NEW.projection_revision,'placement_bucket',NEW.placement_bucket);
        END IF;
        INSERT INTO platform.kafka_event(tenant_id,event_id,source_id,origin,intent_key,entity_type,entity_id,
          canonical_revision,incarnation,mutation_at,correlation_id,intent,timing_origin,created_at)
          VALUES(NEW.tenant_id,(seed->>1)::uuid,seed->>2,orig,key,typ,ent,(seed->>3)::bigint,
            (seed->>4)::uuid,(seed->>5)::timestamptz,seed->>6,reference,seed->>7,(seed->>8)::timestamptz)
          ON CONFLICT(tenant_id,origin,intent_key) DO NOTHING;
        -- The normal timing trigger conservatively treats an index insertion
        -- without a live parent as unlinked. Rehydration has the original proof.
        UPDATE platform.kafka_event SET timing_origin=seed->>7 WHERE tenant_id=NEW.tenant_id
          AND event_id=(seed->>1)::uuid;
        RETURN NEW;
      END $$""")
    for function in ("kafka_seed_immutable()", "kafka_seed_source()", "kafka_restore_source()"):
        op.execute(
            f"REVOKE ALL ON FUNCTION platform.{function} FROM PUBLIC,search_app,search_worker"
        )
    op.execute("""CREATE TRIGGER kafka_seed_origin AFTER INSERT ON platform.kafka_event
      FOR EACH ROW EXECUTE FUNCTION platform.kafka_seed_source()""")
    for table in ("outbox", "catalog_fanout", "index_work"):
        op.execute(f"""CREATE TRIGGER kafka_seed_immutable BEFORE INSERT OR UPDATE OF kafka_replay_seed ON platform.{table}
          FOR EACH ROW EXECUTE FUNCTION platform.kafka_seed_immutable()""")
        # AFTER triggers execute alphabetically. Restore missing evidence before
        # the existing capture trigger resets the reopened work's transport state.
        op.execute(f"""CREATE TRIGGER kafka_00_restore AFTER UPDATE OF state ON platform.{table}
          FOR EACH ROW EXECUTE FUNCTION platform.kafka_restore_source()""")
    op.execute("""CREATE INDEX kafka_event_retention ON platform.kafka_event(tenant_id,created_at,event_id)
      WHERE handled_at IS NOT NULL AND failed_at IS NULL AND handling_outcome IN ('legacy','completed')""")
    op.execute(f"""CREATE OR REPLACE FUNCTION platform.prune_kafka_evidence(p_tenant text,p_before timestamptz,
      p_limit integer,p_watermarks jsonb) RETURNS integer
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE candidate record; entry platform.kafka_event; source_state text; source_seed jsonb;
        source_exists boolean; tbl text; predicate text; bucket smallint; work uuid; gen uuid; item text;
        revision bigint; seed jsonb; removed integer:=0;
      BEGIN
        IF p_tenant IS NULL OR p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)
          OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 OR p_before IS NULL
          OR p_before>clock_timestamp()-interval '7 days'
          OR jsonb_typeof(p_watermarks) IS DISTINCT FROM 'array'
          OR jsonb_array_length(p_watermarks)>64 THEN RAISE EXCEPTION 'INVALID_KAFKA_RETENTION_SCOPE'; END IF;
        IF EXISTS(SELECT FROM jsonb_to_recordset(p_watermarks)
          AS b(partition_id integer,low_offset bigint,committed_offset bigint)
          WHERE partition_id IS NULL OR partition_id<0 OR low_offset IS NULL OR low_offset<0
            OR committed_offset IS NULL OR committed_offset<0)
          OR EXISTS(SELECT partition_id FROM jsonb_to_recordset(p_watermarks)
            AS b(partition_id integer,low_offset bigint,committed_offset bigint)
            GROUP BY partition_id HAVING count(*)>1)
          THEN RAISE EXCEPTION 'INVALID_KAFKA_RETENTION_WATERMARKS'; END IF;
        FOR candidate IN SELECT e.* FROM platform.kafka_event e WHERE {ELIGIBLE}
          AND NOT({VISIBILITY_WAIT})
          ORDER BY e.created_at,e.event_id LIMIT (p_limit*4) LOOP
          EXIT WHEN removed>=p_limit;
          bucket:=(candidate.intent->>'placement_bucket')::smallint;
          work:=(candidate.intent->>'work_id')::uuid;
          gen:=(candidate.intent->>'generation_id')::uuid;
          item:=candidate.entity_id; revision:=(candidate.intent->>'projection_revision')::bigint;
          IF candidate.origin='projection' THEN
            tbl:='outbox'; predicate:='tenant_id=$1 AND work_id=$2 AND placement_bucket=$3';
          ELSIF candidate.origin='fanout' THEN
            tbl:='catalog_fanout'; predicate:='tenant_id=$1 AND work_id=$2';
          ELSE
            tbl:='index_work'; predicate:='tenant_id=$1 AND placement_bucket=$3 AND generation_id=$4 AND item_id=$5 AND projection_revision=$6';
          END IF;
          source_state:=NULL; source_seed:=NULL;
          -- Same source-before-event order as handlers/replay. A concurrent
          -- source holder is skipped, never mistaken for missing terminal work.
          EXECUTE format('SELECT state,kafka_replay_seed FROM platform.%I WHERE %s FOR UPDATE SKIP LOCKED',tbl,predicate)
            INTO source_state,source_seed USING p_tenant,work,bucket,gen,item,revision;
          IF source_state IS NULL THEN
            EXECUTE format('SELECT EXISTS(SELECT FROM platform.%I WHERE %s)',tbl,predicate)
              INTO source_exists USING p_tenant,work,bucket,gen,item,revision;
            IF source_exists THEN CONTINUE; END IF;
          ELSIF source_state NOT IN ('completed','superseded','cancelled') THEN CONTINUE;
          END IF;
          SELECT e.* INTO entry FROM platform.kafka_event e WHERE e.event_id=candidate.event_id AND {ELIGIBLE}
            FOR UPDATE SKIP LOCKED;
          IF NOT FOUND THEN CONTINUE; END IF;
          IF entry.origin='index' AND entry.searchable_at IS NULL
            AND COALESCE(source_state,'missing') NOT IN ('superseded','cancelled')
            AND EXISTS(SELECT FROM platform.search_generation g JOIN platform.canonical_item c
              ON c.tenant_id=g.tenant_id AND c.placement_bucket=g.placement_bucket
              WHERE g.tenant_id=p_tenant AND g.generation_id=(entry.intent->>'generation_id')::uuid
                AND g.state IN ('building','active') AND c.item_id=entry.entity_id AND c.incarnation=entry.incarnation)
            THEN CONTINUE; END IF;
          seed:={SEED.replace("e.", "entry.")};
          IF source_state IS NOT NULL THEN
            IF source_seed IS NULL THEN
              EXECUTE format('UPDATE platform.%I SET kafka_replay_seed=$7 WHERE %s AND kafka_replay_seed IS NULL',tbl,predicate)
                USING p_tenant,work,bucket,gen,item,revision,seed;
            ELSIF source_seed IS DISTINCT FROM seed THEN RAISE EXCEPTION 'KAFKA_REPLAY_SEED_MISMATCH';
            END IF;
          END IF;
          DELETE FROM platform.kafka_event WHERE tenant_id=p_tenant AND event_id=entry.event_id;
          removed:=removed+1;
        END LOOP;
        IF removed>0 THEN
          INSERT INTO platform.kafka_operational_totals(tenant_id,retained_events_deleted)
            VALUES(p_tenant,removed) ON CONFLICT(tenant_id) DO UPDATE SET
              retained_events_deleted=kafka_operational_totals.retained_events_deleted+removed,
              updated_at=clock_timestamp();
        END IF;
        RETURN removed;
      END $$""")


def downgrade() -> None:
    # A redundant seed can be removed only while its identical transport row
    # still exists. Collected provenance must never be lost by a downgrade.
    for table, origin, key in (
        ("outbox", "projection", "w.work_id::text"),
        ("catalog_fanout", "fanout", "w.work_id::text"),
        (
            "index_work",
            "index",
            "w.generation_id::text||':'||w.item_id||':'||w.projection_revision::text",
        ),
    ):
        op.execute(f"""DO $$ BEGIN IF EXISTS(SELECT FROM platform.{table} w
          WHERE w.kafka_replay_seed IS NOT NULL AND NOT EXISTS(SELECT FROM platform.kafka_event e
            WHERE e.tenant_id=w.tenant_id AND e.event_id=(w.kafka_replay_seed->>1)::uuid
              AND e.origin='{origin}' AND e.intent_key={key} AND {SEED}=w.kafka_replay_seed))
          THEN RAISE EXCEPTION 'KAFKA_REPLAY_SEEDS_REQUIRE_RETENTION'; END IF; END $$""")
    for table in ("outbox", "catalog_fanout", "index_work"):
        op.execute(f"DROP TRIGGER kafka_00_restore ON platform.{table}")
        op.execute(f"DROP TRIGGER kafka_seed_immutable ON platform.{table}")
    op.execute("DROP TRIGGER kafka_seed_origin ON platform.kafka_event")
    op.execute("DROP FUNCTION platform.kafka_restore_source()")
    op.execute("DROP FUNCTION platform.kafka_seed_source()")
    op.execute("DROP FUNCTION platform.kafka_seed_immutable()")
    op.execute("DROP INDEX platform.kafka_event_retention")
    for table in ("outbox", "catalog_fanout", "index_work"):
        op.execute(f"ALTER TABLE platform.{table} DROP COLUMN kafka_replay_seed")
    op.execute(OLD_PRUNE.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))


OLD_PRUNE = "CREATE FUNCTION platform.prune_kafka_evidence(p_tenant text,p_before timestamptz,\n      p_limit integer,p_watermarks jsonb) RETURNS integer\n      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$\n      DECLARE removed integer;\n      BEGIN\n        IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)\n          OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 OR p_before IS NULL\n          OR p_before>clock_timestamp()-interval '7 days'\n          OR jsonb_typeof(p_watermarks) IS DISTINCT FROM 'array'\n          OR jsonb_array_length(p_watermarks)>64 THEN\n          RAISE EXCEPTION 'INVALID_KAFKA_RETENTION_SCOPE';\n        END IF;\n        WITH bounds AS (SELECT * FROM jsonb_to_recordset(p_watermarks)\n          AS x(partition_id integer,low_offset bigint,committed_offset bigint)),\n        candidates AS (\n          SELECT e.event_id FROM platform.kafka_event e WHERE e.tenant_id=p_tenant\n            AND e.origin='index' AND e.delivered_at IS NOT NULL AND e.handled_at IS NOT NULL\n            AND e.searchable_at IS NOT NULL AND e.failed_at IS NULL AND e.last_error IS NULL\n            AND e.lease_token IS NULL AND GREATEST(e.created_at,e.mutation_at,e.delivered_at,e.handled_at,\n              e.searchable_at)<p_before\n            AND EXISTS(SELECT FROM bounds b WHERE b.partition_id=e.partition_id\n              AND b.low_offset>e.offset_id AND b.committed_offset>e.offset_id)\n            -- Keep replay identity as long as original source work can be reset.\n            AND NOT EXISTS(SELECT FROM platform.index_work w WHERE w.tenant_id=e.tenant_id\n              AND w.generation_id::text=e.intent->>'generation_id' AND w.item_id=e.entity_id\n              AND w.projection_revision::text=e.intent->>'projection_revision')\n          ORDER BY e.created_at,e.event_id LIMIT p_limit FOR UPDATE OF e SKIP LOCKED),\n        deleted AS (DELETE FROM platform.kafka_event e USING candidates c\n          WHERE e.tenant_id=p_tenant AND e.event_id=c.event_id RETURNING 1)\n        SELECT count(*) INTO removed FROM deleted;\n        IF removed>0 THEN\n          INSERT INTO platform.kafka_operational_totals(tenant_id,retained_events_deleted)\n            VALUES(p_tenant,removed) ON CONFLICT(tenant_id) DO UPDATE SET\n            retained_events_deleted=kafka_operational_totals.retained_events_deleted+removed,\n            updated_at=clock_timestamp();\n        END IF;\n        RETURN removed;\n      END $$"
