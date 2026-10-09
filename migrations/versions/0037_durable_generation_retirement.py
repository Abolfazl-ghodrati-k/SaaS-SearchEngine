"""Atomic logical retirement with immutable evidence; physical indices remain."""

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.generation_retirement (
      placement_bucket smallint NOT NULL,
      tenant_id text NOT NULL,
      retirement_id uuid NOT NULL UNIQUE,
      generation_id uuid NOT NULL,
      generation_plan_id text,
      physical_index text NOT NULL,
      generation_version bigint NOT NULL CHECK (generation_version>0),
      generation_epoch bigint NOT NULL CHECK (generation_epoch>0),
      result_generation_version bigint NOT NULL,
      result_generation_epoch bigint NOT NULL,
      generation_snapshot jsonb NOT NULL,
      source_generation_id uuid,
      source_snapshot jsonb,
      authority_boundary jsonb NOT NULL CHECK (jsonb_typeof(authority_boundary)='array'),
      expected_serving_fence text NOT NULL
        CHECK (expected_serving_fence ~ '^sha256:[0-9a-f]{64}$'),
      requested_principal_id text NOT NULL,
      requested_source_id text NOT NULL,
      requested_request_id text NOT NULL,
      retired_at timestamptz NOT NULL,
      PRIMARY KEY (placement_bucket,tenant_id,generation_id),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      FOREIGN KEY (placement_bucket,tenant_id,source_generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      FOREIGN KEY (tenant_id,generation_plan_id)
        REFERENCES platform.generation_plan ON DELETE RESTRICT,
      CHECK (source_generation_id IS NULL OR source_generation_id<>generation_id),
      CHECK ((source_generation_id IS NULL)=(source_snapshot IS NULL)),
      CHECK (result_generation_version=generation_version+1),
      CHECK (result_generation_epoch=generation_epoch+1),
      CHECK (generation_snapshot->>'state'='retained'),
      CHECK ((generation_snapshot->>'generation_id')::uuid=generation_id),
      CHECK (generation_snapshot->>'tenant_id'=tenant_id),
      CHECK ((generation_snapshot->>'version')::bigint=generation_version),
      CHECK ((generation_snapshot->>'epoch')::bigint=generation_epoch),
      CHECK (generation_snapshot->>'physical_index'=physical_index),
      CHECK ((generation_snapshot->>'generation_plan_id')
        IS NOT DISTINCT FROM generation_plan_id),
      CHECK (source_snapshot IS NULL OR
        ((source_snapshot->>'generation_id')::uuid=source_generation_id
          AND source_snapshot->>'tenant_id'=tenant_id
          AND source_snapshot->>'state'='active'))
    )""")
    op.execute("""CREATE INDEX generation_retirement_history
      ON platform.generation_retirement (tenant_id,retired_at DESC)""")
    op.execute("ALTER TABLE platform.generation_retirement ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_retirement FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY generation_retirement_app ON platform.generation_retirement
      FOR SELECT TO search_app USING (tenant_id=current_setting('app.tenant_id',true)
        AND requested_source_id=current_setting('app.source_id',true))""")
    op.execute("""CREATE POLICY generation_retirement_worker ON platform.generation_retirement
      FOR SELECT TO search_worker USING (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT SELECT ON platform.generation_retirement TO search_app,search_worker")
    op.execute("""CREATE FUNCTION platform.guard_retirement_evidence() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      IF NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Terminal retirement evidence is immutable';
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_retirement_evidence BEFORE UPDATE
      ON platform.generation_retirement FOR EACH ROW
      EXECUTE FUNCTION platform.guard_retirement_evidence()""")

    # Extend, rather than replace, Task 13's provenance/version/lease guard.
    op.execute("""CREATE FUNCTION platform.guard_generation_eligibility() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      IF NEW.state<>OLD.state THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || OLD.tenant_id,0));
        IF OLD.state='active' AND NEW.state='retired' THEN
          RAISE EXCEPTION 'Active generation cannot be retired';
        END IF;
        IF OLD.state='retired' THEN
          RAISE EXCEPTION 'Retired generation is terminal';
        END IF;
      END IF;
      IF OLD.state='retired' AND
        ROW(NEW.retired_at,NEW.activated_at,NEW.retained_at) IS DISTINCT FROM
        ROW(OLD.retired_at,OLD.activated_at,OLD.retained_at) THEN
        RAISE EXCEPTION 'Retired lifecycle timestamps are immutable';
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_eligibility BEFORE UPDATE
      ON platform.search_generation FOR EACH ROW
      EXECUTE FUNCTION platform.guard_generation_eligibility()""")

    op.execute("""CREATE FUNCTION platform.commit_generation_retirement(
      p_tenant text,p_source text,p_principal text,p_request text,p_retirement uuid,
      p_generation uuid,p_version bigint,p_epoch bigint,p_source_snapshot jsonb,
      p_boundary jsonb,p_fence text)
      RETURNS void LANGUAGE plpgsql SECURITY DEFINER
      SET search_path=pg_catalog,platform SET timezone='UTC' AS $$
      DECLARE target platform.search_generation%ROWTYPE;
        serving jsonb; boundary jsonb; finished timestamptz;
        canonical_fence text; actual_fence text; serving_history_count bigint;
      BEGIN
      IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)
        OR p_source IS DISTINCT FROM current_setting('app.source_id',true)
        OR NOT EXISTS (SELECT FROM platform.source_registration
          WHERE tenant_id=p_tenant AND source_id=p_source AND active
            AND principal_id=p_principal)
      THEN RAISE EXCEPTION 'RETIREMENT_CONTROL_FORBIDDEN'; END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || p_tenant,0));
      SELECT COALESCE(jsonb_agg(to_jsonb(b) ORDER BY b.source_id,b.scope_id),'[]'::jsonb)
        INTO boundary FROM platform.capture_generation_rebuild_boundary(p_tenant,p_source) b;
      IF boundary='[]'::jsonb OR boundary IS DISTINCT FROM p_boundary THEN
        RAISE EXCEPTION 'RETIREMENT_AUTHORITY_STALE';
      END IF;
      SELECT * INTO target FROM platform.search_generation
        WHERE tenant_id=p_tenant AND generation_id=p_generation FOR UPDATE;
      SELECT to_jsonb(g) INTO serving FROM platform.search_generation g
        WHERE tenant_id=p_tenant AND state='active' FOR UPDATE;
      IF serving IS NULL THEN
        SELECT count(*) INTO serving_history_count FROM platform.search_generation
          WHERE tenant_id=p_tenant AND activated_at IS NOT NULL;
        canonical_fence := format(
          '{"kind":"bootstrap","serving_history_count":%s}',serving_history_count);
      ELSE
        canonical_fence := format(
          '{"activated_at":%s,"epoch":%s,"generation_id":%s,' ||
          '"placement_bucket":%s,"version":%s}',
          to_jsonb(to_char((serving->>'activated_at')::timestamptz,
            CASE WHEN mod(extract(microseconds FROM
              (serving->>'activated_at')::timestamptz),1000000)=0
              THEN 'YYYY-MM-DD"T"HH24:MI:SSOF'
              ELSE 'YYYY-MM-DD"T"HH24:MI:SS.USOF' END) || chr(58) || '00')::text,
          serving->>'epoch',
          to_jsonb(serving->>'generation_id')::text,serving->>'placement_bucket',
          serving->>'version');
      END IF;
      actual_fence := 'sha256:' || encode(sha256(convert_to(canonical_fence,'UTF8')),'hex');
      IF target.generation_id IS NULL OR target.state<>'retained'
        OR target.version IS DISTINCT FROM p_version
        OR target.epoch IS DISTINCT FROM p_epoch
        OR serving IS DISTINCT FROM p_source_snapshot
        OR actual_fence IS DISTINCT FROM p_fence THEN
        RAISE EXCEPTION 'RETIREMENT_SERVING_FENCE_STALE';
      END IF;
      finished := clock_timestamp();
      INSERT INTO platform.generation_retirement
        (placement_bucket,tenant_id,retirement_id,generation_id,generation_plan_id,
         physical_index,generation_version,generation_epoch,result_generation_version,
         result_generation_epoch,generation_snapshot,source_generation_id,source_snapshot,
         authority_boundary,expected_serving_fence,requested_principal_id,
         requested_source_id,requested_request_id,retired_at)
      VALUES (target.placement_bucket,p_tenant,p_retirement,p_generation,
        target.generation_plan_id,target.physical_index,target.version,target.epoch,
        target.version+1,target.epoch+1,to_jsonb(target),
        (serving->>'generation_id')::uuid,serving,boundary,p_fence,p_principal,
        p_source,p_request,finished);
      UPDATE platform.search_generation SET state='retired',version=version+1,
        epoch=epoch+1,retired_at=finished
        WHERE tenant_id=p_tenant AND generation_id=p_generation
          AND state='retained' AND version=p_version AND epoch=p_epoch;
      INSERT INTO platform.generation_transition
        (placement_bucket,tenant_id,generation_id,version,state,actor)
      VALUES (target.placement_bucket,p_tenant,p_generation,target.version+1,
        'retired',left('source:' || p_source,128));

      -- Fence and cancel pre-existing projection deliveries, preserving their audit
      -- rows. This is PostgreSQL work cancellation, never OpenSearch mutation.
      INSERT INTO platform.visibility_transition
        (placement_bucket,tenant_id,generation_id,item_id,projection_revision,
         attempt,state,actor,reason)
      SELECT placement_bucket,tenant_id,generation_id,item_id,projection_revision,
        attempts,'cancelled','retirement','generation_retired'
        FROM platform.visibility_work WHERE tenant_id=p_tenant
          AND generation_id=p_generation AND state NOT IN ('completed','cancelled');
      UPDATE platform.visibility_work SET state='cancelled',worker_id=NULL,
        lease_token=NULL,lease_until=NULL WHERE tenant_id=p_tenant
          AND generation_id=p_generation AND state NOT IN ('completed','cancelled');
      INSERT INTO platform.index_transition
        (placement_bucket,tenant_id,generation_id,item_id,projection_revision,
         attempt,state,actor,reason)
      SELECT placement_bucket,tenant_id,generation_id,item_id,projection_revision,
        attempts,'cancelled','retirement','generation_retired'
        FROM platform.index_work WHERE tenant_id=p_tenant
          AND generation_id=p_generation AND state NOT IN ('completed','cancelled');
      UPDATE platform.index_work SET state='cancelled',worker_id=NULL,
        lease_token=NULL,lease_until=NULL WHERE tenant_id=p_tenant
          AND generation_id=p_generation AND state NOT IN ('completed','cancelled');
      END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.commit_generation_retirement FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.commit_generation_retirement TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.generation_retirement) THEN
      RAISE EXCEPTION 'Retain immutable generation retirement evidence'; END IF; END $$""")
    op.execute("DROP FUNCTION platform.commit_generation_retirement")
    op.execute("DROP TRIGGER guard_generation_eligibility ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_eligibility()")
    op.execute("DROP TRIGGER guard_retirement_evidence ON platform.generation_retirement")
    op.execute("DROP FUNCTION platform.guard_retirement_evidence()")
    op.execute("DROP TABLE platform.generation_retirement")
