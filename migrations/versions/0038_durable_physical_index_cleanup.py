"""Separate, immutable deletion authority and leased physical cleanup evidence."""

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.generation_cleanup (
      placement_bucket smallint NOT NULL, tenant_id text NOT NULL,
      generation_id uuid NOT NULL, cleanup_id uuid NOT NULL UNIQUE,
      retirement_id uuid NOT NULL REFERENCES platform.generation_retirement(retirement_id),
      generation_plan_id text NOT NULL,
      physical_index text NOT NULL UNIQUE,
      generation_version bigint NOT NULL CHECK (generation_version>0),
      generation_epoch bigint NOT NULL CHECK (generation_epoch>0),
      generation_snapshot jsonb NOT NULL,
      expected_serving_fence text NOT NULL CHECK
        (expected_serving_fence ~ '^sha256:[0-9a-f]{64}$'),
      index_contract_digest text NOT NULL CHECK
        (index_contract_digest ~ '^sha256:[0-9a-f]{64}$'),
      ownership jsonb NOT NULL CHECK (jsonb_typeof(ownership)='object'),
      requested_principal_id text NOT NULL, requested_source_id text NOT NULL,
      requested_request_id text NOT NULL,
      status text NOT NULL DEFAULT 'pending' CHECK
        (status IN ('pending','cleaning','retry_wait','cleaned','invalidated','failed')),
      attempts bigint NOT NULL DEFAULT 0 CHECK (attempts>=0),
      worker_id text, lease_token uuid, lease_until timestamptz,
      index_uuid text, identity_verified_at timestamptz,
      execution_serving_fence text CHECK
        (execution_serving_fence ~ '^sha256:[0-9a-f]{64}$'),
      last_error_code text, last_error_message text,
      deletion_observation text CHECK (deletion_observation IN ('deleted','already_absent')),
      requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      started_at timestamptz, completed_at timestamptz,
      PRIMARY KEY (placement_bucket,tenant_id,generation_id),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.generation_index_construction ON DELETE RESTRICT,
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.generation_retirement ON DELETE RESTRICT,
      FOREIGN KEY (tenant_id,generation_plan_id) REFERENCES platform.generation_plan,
      CHECK (physical_index='sp-title-v1-' || replace(generation_id::text,'-','')),
      CHECK ((status='cleaning')=(worker_id IS NOT NULL AND lease_token IS NOT NULL
        AND lease_until IS NOT NULL)),
      CHECK (status='cleaning' OR
        (worker_id IS NULL AND lease_token IS NULL AND lease_until IS NULL)),
      CHECK ((status IN ('cleaned','invalidated','failed'))=(completed_at IS NOT NULL)),
      CHECK ((status='cleaned')=(deletion_observation IS NOT NULL)),
      CHECK (status<>'cleaned' OR
        (identity_verified_at IS NOT NULL AND execution_serving_fence IS NOT NULL))
    )""")
    op.execute("""CREATE INDEX generation_cleanup_due
      ON platform.generation_cleanup(tenant_id,next_attempt_at,requested_at)
      WHERE status IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX generation_cleanup_expired
      ON platform.generation_cleanup(tenant_id,lease_until) WHERE status='cleaning'""")
    # This definer proof sees global physical ownership but returns only a boolean
    # for the authenticated tenant. Runtime roles cannot supply foreign authority.
    op.execute("""CREATE FUNCTION platform.generation_cleanup_eligible(p_tenant text,p_generation uuid)
      RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
      SET search_path=pg_catalog,platform AS $$
      DECLARE g platform.search_generation%ROWTYPE;
        r platform.generation_retirement%ROWTYPE; c platform.generation_index_construction%ROWTYPE;
      BEGIN
      IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true) THEN RETURN false; END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || p_tenant,0));
      SELECT * INTO g FROM platform.search_generation
        WHERE tenant_id=p_tenant AND generation_id=p_generation FOR UPDATE;
      SELECT * INTO r FROM platform.generation_retirement
        WHERE tenant_id=p_tenant AND generation_id=p_generation;
      SELECT * INTO c FROM platform.generation_index_construction
        WHERE tenant_id=p_tenant AND generation_id=p_generation;
      RETURN COALESCE(g.generation_id IS NOT NULL AND g.state='retired'
        AND g.generation_plan_id IS NOT NULL AND r.generation_id IS NOT NULL
        AND g.physical_index=r.physical_index AND g.generation_plan_id=r.generation_plan_id
        AND g.version=r.result_generation_version AND g.epoch=r.result_generation_epoch
        AND g.retired_at=r.retired_at
        AND (to_jsonb(g)-ARRAY['state','version','epoch','retired_at'])=
            (r.generation_snapshot-ARRAY['state','version','epoch','retired_at'])
        AND c.status='completed' AND c.verified_at IS NOT NULL
        AND c.physical_index=g.physical_index AND c.generation_plan_id=g.generation_plan_id
        AND c.compilation_id=g.compilation_id
        AND c.compiled_semantic_digest=g.compiled_semantic_digest
        AND c.compiler_version=g.compiler_version
        AND c.artifact_schema_version=g.artifact_schema_version
        AND EXISTS (SELECT FROM platform.plan_generation_activation a
          WHERE a.tenant_id=p_tenant AND a.generation_id=p_generation AND a.status='active'
            AND a.generation_plan_id=g.generation_plan_id AND a.physical_index=g.physical_index
            AND a.registry_id=g.registry_id AND a.registry_revision=g.target_registry_revision
            AND a.compilation_id=g.compilation_id AND a.compiled_semantic_digest=g.compiled_semantic_digest
            AND a.index_contract_digest=c.index_contract_digest AND a.schema_version=g.schema_version)
        AND NOT EXISTS (SELECT FROM platform.search_generation other
          WHERE other.physical_index=g.physical_index
            AND (other.placement_bucket,other.tenant_id,other.generation_id)<>
                (g.placement_bucket,g.tenant_id,g.generation_id))
        AND NOT EXISTS (SELECT FROM platform.generation_rebuild
          WHERE tenant_id=p_tenant AND generation_id=p_generation
            AND status IN ('pending','rebuilding','retry_wait'))
        AND NOT EXISTS (SELECT FROM platform.generation_catchup
          WHERE tenant_id=p_tenant AND generation_id=p_generation
            AND status IN ('pending','catching_up','retry_wait'))
        AND NOT EXISTS (SELECT FROM platform.generation_validation
          WHERE tenant_id=p_tenant AND generation_id=p_generation
            AND status IN ('pending','validating','retry_wait'))
        AND NOT EXISTS (SELECT FROM platform.plan_generation_activation
          WHERE tenant_id=p_tenant AND
            (generation_id=p_generation OR previous_generation_id=p_generation)
            AND status IN ('pending','activating','retry_wait'))
        AND NOT EXISTS (SELECT FROM platform.generation_rollback
          WHERE tenant_id=p_tenant AND
            (target_generation_id=p_generation OR source_generation_id=p_generation)
            AND status IN ('pending','rolling_back','retry_wait'))
        AND NOT EXISTS (SELECT FROM platform.index_work
          WHERE tenant_id=p_tenant AND generation_id=p_generation
            AND state NOT IN ('completed','cancelled'))
        AND NOT EXISTS (SELECT FROM platform.visibility_work
          WHERE tenant_id=p_tenant AND generation_id=p_generation
            AND state NOT IN ('completed','cancelled'))
        AND NOT EXISTS (SELECT FROM platform.reconciliation_work
          WHERE tenant_id=p_tenant AND generation_id=p_generation
            AND state IN ('pending','processing','retry_wait','waiting')),false);
      END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.generation_cleanup_eligible FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.generation_cleanup_eligible TO search_app,search_worker"
    )
    op.execute("""CREATE FUNCTION platform.generation_cleanup_serving_fence(p_tenant text)
      RETURNS text LANGUAGE plpgsql SECURITY DEFINER
      SET search_path=pg_catalog,platform SET timezone='UTC' AS $$
      DECLARE serving jsonb; canonical_fence text; history_count bigint;
      BEGIN
      IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true) THEN
        RAISE EXCEPTION 'Cleanup tenant context mismatch'; END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || p_tenant,0));
      SELECT to_jsonb(g) INTO serving FROM platform.search_generation g
        WHERE tenant_id=p_tenant AND state='active';
      IF serving IS NULL THEN
        SELECT count(*) INTO history_count FROM platform.search_generation
          WHERE tenant_id=p_tenant AND activated_at IS NOT NULL;
        canonical_fence := format(
          '{"kind":"bootstrap","serving_history_count":%s}',history_count);
      ELSE
        canonical_fence := format(
          '{"activated_at":%s,"epoch":%s,"generation_id":%s,' ||
          '"placement_bucket":%s,"version":%s}',
          to_jsonb(to_char((serving->>'activated_at')::timestamptz,
            CASE WHEN mod(extract(microseconds FROM
              (serving->>'activated_at')::timestamptz),1000000)=0
              THEN 'YYYY-MM-DD"T"HH24:MI:SSOF'
              ELSE 'YYYY-MM-DD"T"HH24:MI:SS.USOF' END) || chr(58) || '00')::text,
          serving->>'epoch',to_jsonb(serving->>'generation_id')::text,
          serving->>'placement_bucket',serving->>'version');
      END IF;
      RETURN 'sha256:' || encode(sha256(convert_to(canonical_fence,'UTF8')),'hex');
      END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.generation_cleanup_serving_fence FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.generation_cleanup_serving_fence TO search_app,search_worker"
    )
    op.execute("""CREATE FUNCTION platform.guard_generation_cleanup() RETURNS trigger
      LANGUAGE plpgsql AS $$
      DECLARE g jsonb; r platform.generation_retirement%ROWTYPE;
        c platform.generation_index_construction%ROWTYPE;
      BEGIN
      IF TG_OP='UPDATE' THEN
        IF OLD.status IN ('cleaned','invalidated','failed') AND NEW IS DISTINCT FROM OLD THEN
          RAISE EXCEPTION 'Terminal cleanup evidence is immutable'; END IF;
        IF (to_jsonb(NEW)-ARRAY['status','attempts','worker_id','lease_token','lease_until',
          'index_uuid','identity_verified_at','execution_serving_fence','last_error_code',
          'last_error_message','deletion_observation','updated_at','next_attempt_at',
          'started_at','completed_at']) IS DISTINCT FROM
          (to_jsonb(OLD)-ARRAY['status','attempts','worker_id','lease_token','lease_until',
          'index_uuid','identity_verified_at','execution_serving_fence','last_error_code',
          'last_error_message','deletion_observation','updated_at','next_attempt_at',
          'started_at','completed_at']) THEN
          RAISE EXCEPTION 'Cleanup authority is immutable'; END IF;
        IF OLD.index_uuid IS NOT NULL AND NEW.index_uuid IS DISTINCT FROM OLD.index_uuid THEN
          RAISE EXCEPTION 'Cleanup physical incarnation is immutable'; END IF;
        IF NEW.status='cleaned' AND OLD.status<>'cleaning' THEN
          RAISE EXCEPTION 'Cleanup completion requires a leased attempt'; END IF;
        IF NEW.status='cleaned' AND (NOT
          platform.generation_cleanup_eligible(NEW.tenant_id,NEW.generation_id)
          OR OLD.lease_until<=clock_timestamp()
          OR NEW.execution_serving_fence IS DISTINCT FROM
            platform.generation_cleanup_serving_fence(NEW.tenant_id)) THEN
          RAISE EXCEPTION 'Cleanup eligibility changed'; END IF;
        RETURN NEW;
      END IF;
      IF NEW.status<>'pending' OR NEW.attempts<>0 OR NEW.index_uuid IS NOT NULL
        OR NEW.identity_verified_at IS NOT NULL OR NEW.execution_serving_fence IS NOT NULL
        OR NEW.started_at IS NOT NULL OR NEW.last_error_code IS NOT NULL
        OR NEW.last_error_message IS NOT NULL
        OR NOT platform.generation_cleanup_eligible(NEW.tenant_id,NEW.generation_id) THEN
        RAISE EXCEPTION 'Cleanup requires coherent retired authority'; END IF;
      SELECT to_jsonb(t) INTO g FROM platform.search_generation t
        WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.generation_id;
      SELECT * INTO r FROM platform.generation_retirement
        WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.generation_id;
      SELECT * INTO c FROM platform.generation_index_construction
        WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.generation_id;
      IF g IS DISTINCT FROM NEW.generation_snapshot
        OR r.retirement_id IS DISTINCT FROM NEW.retirement_id
        OR r.result_generation_version IS DISTINCT FROM NEW.generation_version
        OR r.result_generation_epoch IS DISTINCT FROM NEW.generation_epoch
        OR r.physical_index IS DISTINCT FROM NEW.physical_index
        OR r.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR c.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
        OR NEW.expected_serving_fence IS DISTINCT FROM
          platform.generation_cleanup_serving_fence(NEW.tenant_id)
        OR NEW.ownership IS DISTINCT FROM jsonb_build_object(
          'ownership_schema_version','compiled-index-ownership/1.0',
          'tenant_id',NEW.tenant_id,'generation_id',NEW.generation_id::text,
          'generation_plan_id',NEW.generation_plan_id,'registry_id',g->>'registry_id',
          'activation_id',g->>'activation_id',
          'target_registry_revision',(g->>'target_registry_revision')::bigint,
          'target_registry_semantic_digest',g->>'target_registry_semantic_digest',
          'compilation_id',g->>'compilation_id','compiler_version',g->>'compiler_version',
          'artifact_schema_version',g->>'artifact_schema_version',
          'compiled_semantic_digest',g->>'compiled_semantic_digest',
          'index_contract_digest',NEW.index_contract_digest)
        OR NEW.ownership->>'tenant_id' IS DISTINCT FROM NEW.tenant_id
        OR NEW.ownership->>'generation_id' IS DISTINCT FROM NEW.generation_id::text
        OR NEW.ownership->>'generation_plan_id' IS DISTINCT FROM NEW.generation_plan_id
        OR NEW.ownership->>'index_contract_digest' IS DISTINCT FROM NEW.index_contract_digest
        OR NOT EXISTS (SELECT FROM platform.source_registration
          WHERE tenant_id=NEW.tenant_id AND source_id=NEW.requested_source_id
            AND principal_id=NEW.requested_principal_id AND active)
        OR NOT EXISTS (SELECT FROM platform.ownership_scope
          WHERE tenant_id=NEW.tenant_id AND source_id=NEW.requested_source_id
            AND lifecycle_allowed)
      THEN RAISE EXCEPTION 'Cleanup authority provenance is incoherent'; END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_cleanup BEFORE INSERT OR UPDATE
      ON platform.generation_cleanup FOR EACH ROW EXECUTE FUNCTION platform.guard_generation_cleanup()""")
    op.execute("ALTER TABLE platform.generation_cleanup ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_cleanup FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY cleanup_app ON platform.generation_cleanup TO search_app
      USING (tenant_id=current_setting('app.tenant_id',true)) WITH CHECK
        (tenant_id=current_setting('app.tenant_id',true)
          AND requested_source_id=current_setting('app.source_id',true))""")
    op.execute("""CREATE POLICY cleanup_worker ON platform.generation_cleanup TO search_worker
      USING (tenant_id=current_setting('app.tenant_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT SELECT,INSERT ON platform.generation_cleanup TO search_app")
    op.execute("GRANT SELECT ON platform.generation_cleanup TO search_worker")
    op.execute("""GRANT UPDATE(status,attempts,worker_id,lease_token,lease_until,index_uuid,
      identity_verified_at,execution_serving_fence,last_error_code,last_error_message,
      deletion_observation,updated_at,next_attempt_at,started_at,completed_at)
      ON platform.generation_cleanup TO search_worker""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.generation_cleanup) THEN
      RAISE EXCEPTION 'Retain durable physical cleanup evidence'; END IF; END $$""")
    op.execute("DROP TABLE platform.generation_cleanup")
    op.execute("DROP FUNCTION platform.guard_generation_cleanup()")
    op.execute("DROP FUNCTION platform.generation_cleanup_eligible(text,uuid)")
    op.execute("DROP FUNCTION IF EXISTS platform.generation_cleanup_serving_fence(text)")
