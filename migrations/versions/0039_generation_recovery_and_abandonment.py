"""Durable attempt lineage and managed never-served generation reclamation."""

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

OLD_CLEANUP_GUARD = """CREATE FUNCTION platform.guard_generation_cleanup() RETURNS trigger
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
      RETURN NEW; END $$"""

ELIGIBLE = """CREATE OR REPLACE FUNCTION platform.generation_cleanup_eligible(p_tenant text,p_generation uuid)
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
      RETURN COALESCE(g.generation_id IS NOT NULL AND ((g.state='retired'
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
         ) OR (g.state='abandoned' AND EXISTS (SELECT FROM platform.generation_abandonment a
          WHERE a.tenant_id=p_tenant AND a.generation_id=p_generation
            AND a.result_generation_version=g.version AND a.result_generation_epoch=g.epoch
            AND (to_jsonb(g)-ARRAY['state','version','epoch'])=
                (a.generation_snapshot-ARRAY['state','version','epoch'])
            AND g.activated_at IS NULL AND g.retained_at IS NULL)
          AND ((c.status='completed' AND c.verified_at IS NOT NULL)
            OR (c.status='failed' AND c.last_error_code='GENERATION_ABANDONED'))
          AND c.physical_index=g.physical_index AND c.generation_plan_id=g.generation_plan_id
          AND c.compilation_id=g.compilation_id AND c.compiled_semantic_digest=g.compiled_semantic_digest
          AND c.compiler_version=g.compiler_version AND c.artifact_schema_version=g.artifact_schema_version))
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
      END $$"""

CLEANUP_GUARD = """CREATE OR REPLACE FUNCTION platform.guard_generation_cleanup() RETURNS trigger
      LANGUAGE plpgsql AS $$
      DECLARE g jsonb; r platform.generation_retirement%ROWTYPE;
        c platform.generation_index_construction%ROWTYPE; a platform.generation_abandonment%ROWTYPE;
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
      SELECT * INTO a FROM platform.generation_abandonment
        WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.generation_id;
      IF g IS DISTINCT FROM NEW.generation_snapshot
        OR (g->>'state'='retired' AND (
          r.retirement_id IS DISTINCT FROM NEW.retirement_id
          OR r.result_generation_version IS DISTINCT FROM NEW.generation_version
          OR r.result_generation_epoch IS DISTINCT FROM NEW.generation_epoch
          OR r.physical_index IS DISTINCT FROM NEW.physical_index
          OR r.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id))
        OR (g->>'state'='abandoned' AND (
          a.abandonment_id IS DISTINCT FROM NEW.abandonment_id
          OR a.result_generation_version IS DISTINCT FROM NEW.generation_version
          OR a.result_generation_epoch IS DISTINCT FROM NEW.generation_epoch
          OR a.physical_index IS DISTINCT FROM NEW.physical_index
          OR a.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id))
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
      RETURN NEW; END $$"""

ABANDON = """CREATE FUNCTION platform.commit_generation_abandonment(
 p_tenant text,p_source text,p_principal text,p_request text,p_generation uuid,
 p_abandonment uuid,p_reason text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
DECLARE target platform.search_generation%ROWTYPE; t text; live boolean;
BEGIN
 IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)
   OR p_source IS DISTINCT FROM current_setting('app.source_id',true)
   OR NOT EXISTS (SELECT FROM platform.source_registration WHERE tenant_id=p_tenant
     AND source_id=p_source AND principal_id=p_principal AND active)
   OR NOT EXISTS (SELECT FROM platform.ownership_scope WHERE tenant_id=p_tenant
     AND source_id=p_source AND lifecycle_allowed)
 THEN RAISE EXCEPTION 'ABANDONMENT_CONTROL_FORBIDDEN'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || p_tenant,0));
 PERFORM pg_advisory_xact_lock(hashtextextended('generation-resource:' || p_generation::text,0));
 SELECT * INTO target FROM platform.search_generation WHERE tenant_id=p_tenant
   AND generation_id=p_generation FOR UPDATE;
 IF target.generation_id IS NULL OR target.state NOT IN ('creating','building')
   OR target.generation_plan_id IS NULL OR target.activated_at IS NOT NULL
   OR target.retained_at IS NOT NULL THEN RAISE EXCEPTION 'ABANDONMENT_NOT_ELIGIBLE'; END IF;
 IF EXISTS (SELECT FROM platform.plan_generation_activation WHERE tenant_id=p_tenant
   AND (generation_id=p_generation OR previous_generation_id=p_generation)
   AND status IN ('pending','activating','retry_wait'))
   OR EXISTS (SELECT FROM platform.generation_rollback WHERE tenant_id=p_tenant
     AND (target_generation_id=p_generation OR source_generation_id=p_generation))
 THEN RAISE EXCEPTION 'ABANDONMENT_TRANSITION_IN_PROGRESS'; END IF;
 FOREACH t IN ARRAY ARRAY['generation_index_construction','generation_rebuild',
   'generation_catchup_attempt','generation_validation_attempt','index_work',
   'visibility_work','reconciliation_work'] LOOP
   EXECUTE format('SELECT 1 FROM platform.%I WHERE tenant_id=$1 AND generation_id=$2 FOR UPDATE',t) USING p_tenant,p_generation;
   EXECUTE format('SELECT EXISTS (SELECT FROM platform.%I WHERE tenant_id=$1 AND generation_id=$2 AND lease_until>clock_timestamp())',t)
     INTO live USING p_tenant,p_generation;
   IF live THEN RAISE EXCEPTION 'ABANDONMENT_WORKERS_AUTHORITATIVE'; END IF;
 END LOOP;
 INSERT INTO platform.generation_abandonment
   (placement_bucket,tenant_id,generation_id,abandonment_id,generation_plan_id,physical_index,
    generation_snapshot,result_generation_version,result_generation_epoch,reason,
    expected_serving_fence,requested_principal_id,requested_source_id,requested_request_id)
 VALUES (target.placement_bucket,p_tenant,p_generation,p_abandonment,target.generation_plan_id,
   target.physical_index,to_jsonb(target),target.version+1,target.epoch+1,p_reason,
   platform.generation_cleanup_serving_fence(p_tenant),p_principal,p_source,p_request);
 UPDATE platform.search_generation SET state='abandoned',version=version+1,epoch=epoch+1
   WHERE tenant_id=p_tenant AND generation_id=p_generation;
 INSERT INTO platform.generation_transition
   (placement_bucket,tenant_id,generation_id,version,state,actor)
 VALUES (target.placement_bucket,p_tenant,p_generation,target.version+1,'abandoned',left('source:' || p_source,128));
 UPDATE platform.generation_index_construction SET status='failed',last_error_code='GENERATION_ABANDONED',
   completed_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL
   WHERE tenant_id=p_tenant AND generation_id=p_generation AND status IN ('pending','constructing','retry_wait');
 UPDATE platform.generation_rebuild SET status='superseded',phase='done',last_error_code='GENERATION_ABANDONED',
   completed_at=clock_timestamp(),updated_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL
   WHERE tenant_id=p_tenant AND generation_id=p_generation AND status IN ('pending','rebuilding','retry_wait');
 UPDATE platform.generation_catchup SET status='superseded',phase='done',last_error_code='GENERATION_ABANDONED',
   completed_at=clock_timestamp(),updated_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL
   WHERE tenant_id=p_tenant AND generation_id=p_generation AND status IN ('pending','catching_up','retry_wait');
 UPDATE platform.generation_validation SET status='superseded',phase='done',readiness_result='invalidated',
   last_error_code='GENERATION_ABANDONED',completed_at=clock_timestamp(),updated_at=clock_timestamp(),
   worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE tenant_id=p_tenant
   AND generation_id=p_generation AND status IN ('pending','validating','retry_wait');
 INSERT INTO platform.index_transition
   (placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempt,state,actor,reason)
 SELECT placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempts,
   'cancelled','abandonment','generation_abandoned' FROM platform.index_work
   WHERE tenant_id=p_tenant AND generation_id=p_generation AND state NOT IN ('completed','cancelled');
 UPDATE platform.index_work SET state='cancelled',worker_id=NULL,lease_token=NULL,lease_until=NULL
   WHERE tenant_id=p_tenant AND generation_id=p_generation AND state NOT IN ('completed','cancelled');
 INSERT INTO platform.visibility_transition
   (placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempt,state,actor,reason)
 SELECT placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempts,
   'cancelled','abandonment','generation_abandoned' FROM platform.visibility_work
   WHERE tenant_id=p_tenant AND generation_id=p_generation AND state NOT IN ('completed','cancelled');
 UPDATE platform.visibility_work SET state='cancelled',worker_id=NULL,lease_token=NULL,lease_until=NULL
   WHERE tenant_id=p_tenant AND generation_id=p_generation AND state NOT IN ('completed','cancelled');
 UPDATE platform.reconciliation_work SET state='superseded',completed_at=clock_timestamp(),
   worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE tenant_id=p_tenant
   AND generation_id=p_generation AND state IN ('pending','processing','retry_wait','waiting');
END $$
"""

OLD_GENERATION_GUARD = """CREATE FUNCTION platform.guard_generation_transition() RETURNS trigger
      LANGUAGE plpgsql AS $$ DECLARE authorized boolean; BEGIN
      IF ROW(NEW.placement_bucket,NEW.tenant_id,NEW.generation_id,NEW.physical_index,
             NEW.schema_version,NEW.generation_plan_id,NEW.registry_id,NEW.activation_id,
             NEW.target_registry_revision,NEW.target_registry_semantic_digest,
             NEW.compilation_id,NEW.compiler_version,NEW.artifact_schema_version,
             NEW.compiled_semantic_digest,NEW.planning_policy_version,NEW.planned_transition,
             NEW.construction_principal_id,NEW.construction_source_id,
             NEW.construction_request_id,NEW.created_at)
         IS DISTINCT FROM
         ROW(OLD.placement_bucket,OLD.tenant_id,OLD.generation_id,OLD.physical_index,
             OLD.schema_version,OLD.generation_plan_id,OLD.registry_id,OLD.activation_id,
             OLD.target_registry_revision,OLD.target_registry_semantic_digest,
             OLD.compilation_id,OLD.compiler_version,OLD.artifact_schema_version,
             OLD.compiled_semantic_digest,OLD.planning_policy_version,OLD.planned_transition,
             OLD.construction_principal_id,OLD.construction_source_id,
             OLD.construction_request_id,OLD.created_at)
      THEN RAISE EXCEPTION 'Generation identity and construction provenance are immutable'; END IF;
      IF NEW.state<>OLD.state THEN
        IF NOT ((OLD.state='creating' AND NEW.state IN ('building','retired')) OR
                (OLD.state='building' AND NEW.state IN ('active','retired')) OR
                (OLD.state='active' AND NEW.state IN ('retained','retired')) OR
                (OLD.state='retained' AND NEW.state IN ('active','retired')))
        THEN RAISE EXCEPTION 'Invalid generation transition'; END IF;
        IF current_user='search_worker' THEN
          authorized := OLD.state='creating' AND NEW.state='building';
          IF NOT authorized AND OLD.state='building' AND NEW.state='active'
            AND OLD.generation_plan_id IS NOT NULL THEN
            SELECT EXISTS (SELECT FROM platform.plan_generation_activation a
              WHERE a.tenant_id=OLD.tenant_id AND a.generation_id=OLD.generation_id
                AND a.generation_plan_id=OLD.generation_plan_id AND a.status='activating'
                AND a.generation_version=OLD.version AND a.generation_epoch=OLD.epoch
                AND a.lease_until>clock_timestamp()) INTO authorized;
          ELSIF NOT authorized AND OLD.state='active' AND NEW.state='retained' THEN
            SELECT EXISTS (SELECT FROM platform.plan_generation_activation a
              WHERE a.tenant_id=OLD.tenant_id
                AND a.previous_generation_id=OLD.generation_id AND a.status='activating'
                AND a.previous_generation_version=OLD.version
                AND a.previous_generation_epoch=OLD.epoch
                AND a.previous_generation_activated_at=OLD.activated_at
                AND a.lease_until>clock_timestamp())
              OR EXISTS (SELECT FROM platform.generation_rollback r
                WHERE r.tenant_id=OLD.tenant_id
                  AND r.source_generation_id=OLD.generation_id AND r.status='rolling_back'
                  AND r.source_generation_version=OLD.version
                  AND r.source_generation_epoch=OLD.epoch
                  AND r.source_generation_activated_at=OLD.activated_at
                  AND r.lease_until>clock_timestamp()) INTO authorized;
          ELSIF NOT authorized AND OLD.state='retained' AND NEW.state='active' THEN
            SELECT EXISTS (SELECT FROM platform.generation_rollback r
              WHERE r.tenant_id=OLD.tenant_id
                AND r.target_generation_id=OLD.generation_id AND r.status='rolling_back'
                AND r.target_generation_version=OLD.version
                AND r.target_generation_epoch=OLD.epoch
                AND r.lease_until>clock_timestamp()) INTO authorized;
          END IF;
          IF NOT authorized THEN
            RAISE EXCEPTION 'Worker lacks a live serving-transition lease'; END IF;
        END IF;
        IF NEW.version<>OLD.version+1 OR NEW.epoch<>OLD.epoch+
          (CASE WHEN NEW.state='retired' THEN 1 ELSE 0 END)
        THEN RAISE EXCEPTION 'Generation version or epoch mismatch'; END IF;
      ELSIF NEW.version<>OLD.version OR NEW.epoch<>OLD.epoch THEN
        RAISE EXCEPTION 'Generation version requires a lifecycle transition';
      END IF;
      RETURN NEW; END $$"""

GENERATION_GUARD = """CREATE OR REPLACE FUNCTION platform.guard_generation_transition() RETURNS trigger
      LANGUAGE plpgsql AS $$ DECLARE authorized boolean; BEGIN
      IF ROW(NEW.placement_bucket,NEW.tenant_id,NEW.generation_id,NEW.physical_index,
             NEW.schema_version,NEW.generation_plan_id,NEW.registry_id,NEW.activation_id,
             NEW.target_registry_revision,NEW.target_registry_semantic_digest,
             NEW.compilation_id,NEW.compiler_version,NEW.artifact_schema_version,
             NEW.compiled_semantic_digest,NEW.planning_policy_version,NEW.planned_transition,
             NEW.construction_principal_id,NEW.construction_source_id,
             NEW.construction_request_id,NEW.created_at)
         IS DISTINCT FROM
         ROW(OLD.placement_bucket,OLD.tenant_id,OLD.generation_id,OLD.physical_index,
             OLD.schema_version,OLD.generation_plan_id,OLD.registry_id,OLD.activation_id,
             OLD.target_registry_revision,OLD.target_registry_semantic_digest,
             OLD.compilation_id,OLD.compiler_version,OLD.artifact_schema_version,
             OLD.compiled_semantic_digest,OLD.planning_policy_version,OLD.planned_transition,
             OLD.construction_principal_id,OLD.construction_source_id,
             OLD.construction_request_id,OLD.created_at)
      THEN RAISE EXCEPTION 'Generation identity and construction provenance are immutable'; END IF;
      IF NEW.state<>OLD.state THEN
        IF NOT ((OLD.state='creating' AND NEW.state IN ('building','retired','abandoned')) OR
                (OLD.state='building' AND NEW.state IN ('active','retired','abandoned')) OR
                (OLD.state='active' AND NEW.state IN ('retained','retired')) OR
                (OLD.state='retained' AND NEW.state IN ('active','retired')))
        THEN RAISE EXCEPTION 'Invalid generation transition'; END IF;
        IF current_user='search_worker' THEN
          authorized := OLD.state='creating' AND NEW.state='building';
          IF NOT authorized AND OLD.state='building' AND NEW.state='active'
            AND OLD.generation_plan_id IS NOT NULL THEN
            SELECT EXISTS (SELECT FROM platform.plan_generation_activation a
              WHERE a.tenant_id=OLD.tenant_id AND a.generation_id=OLD.generation_id
                AND a.generation_plan_id=OLD.generation_plan_id AND a.status='activating'
                AND a.generation_version=OLD.version AND a.generation_epoch=OLD.epoch
                AND a.lease_until>clock_timestamp()) INTO authorized;
          ELSIF NOT authorized AND OLD.state='active' AND NEW.state='retained' THEN
            SELECT EXISTS (SELECT FROM platform.plan_generation_activation a
              WHERE a.tenant_id=OLD.tenant_id
                AND a.previous_generation_id=OLD.generation_id AND a.status='activating'
                AND a.previous_generation_version=OLD.version
                AND a.previous_generation_epoch=OLD.epoch
                AND a.previous_generation_activated_at=OLD.activated_at
                AND a.lease_until>clock_timestamp())
              OR EXISTS (SELECT FROM platform.generation_rollback r
                WHERE r.tenant_id=OLD.tenant_id
                  AND r.source_generation_id=OLD.generation_id AND r.status='rolling_back'
                  AND r.source_generation_version=OLD.version
                  AND r.source_generation_epoch=OLD.epoch
                  AND r.source_generation_activated_at=OLD.activated_at
                  AND r.lease_until>clock_timestamp()) INTO authorized;
          ELSIF NOT authorized AND OLD.state='retained' AND NEW.state='active' THEN
            SELECT EXISTS (SELECT FROM platform.generation_rollback r
              WHERE r.tenant_id=OLD.tenant_id
                AND r.target_generation_id=OLD.generation_id AND r.status='rolling_back'
                AND r.target_generation_version=OLD.version
                AND r.target_generation_epoch=OLD.epoch
                AND r.lease_until>clock_timestamp()) INTO authorized;
          END IF;
          IF NOT authorized THEN
            RAISE EXCEPTION 'Worker lacks a live serving-transition lease'; END IF;
        END IF;
        IF NEW.version<>OLD.version+1 OR NEW.epoch<>OLD.epoch+
          (CASE WHEN NEW.state IN ('retired','abandoned') THEN 1 ELSE 0 END)
        THEN RAISE EXCEPTION 'Generation version or epoch mismatch'; END IF;
      ELSIF NEW.version<>OLD.version OR NEW.epoch<>OLD.epoch THEN
        RAISE EXCEPTION 'Generation version requires a lifecycle transition';
      END IF;
      RETURN NEW; END $$"""

OLD_ELIGIBLE = """CREATE FUNCTION platform.generation_cleanup_eligible(p_tenant text,p_generation uuid)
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
      END $$"""


def upgrade() -> None:
    # Existing tables become attempt stores. Security-invoker updatable views keep
    # every established worker/query on exactly one current execution resource.
    op.execute("""ALTER TABLE platform.generation_catchup
      ADD COLUMN catchup_id uuid NOT NULL DEFAULT gen_random_uuid(),
      ADD COLUMN attempt_number bigint NOT NULL DEFAULT 1 CHECK (attempt_number>0),
      ADD COLUMN supersedes_id uuid,
      ADD COLUMN is_current boolean NOT NULL DEFAULT true""")
    op.execute("""ALTER TABLE platform.generation_validation
      ADD COLUMN catchup_id uuid,
      ADD COLUMN attempt_number bigint NOT NULL DEFAULT 1 CHECK (attempt_number>0),
      ADD COLUMN supersedes_id uuid,
      ADD COLUMN is_current boolean NOT NULL DEFAULT true,
      ADD COLUMN serving_fence text""")
    op.execute("""UPDATE platform.generation_validation v SET catchup_id=c.catchup_id
      FROM platform.generation_catchup c WHERE
        (v.placement_bucket,v.tenant_id,v.generation_id)=
        (c.placement_bucket,c.tenant_id,c.generation_id)""")
    op.execute("""UPDATE platform.generation_validation v SET serving_fence=p.serving_fence
      FROM platform.generation_plan p WHERE v.tenant_id=p.tenant_id AND v.generation_plan_id=p.plan_id""")
    op.execute("""DO $$ DECLARE fk record; BEGIN
      FOR fk IN SELECT conname FROM pg_constraint
        WHERE conrelid='platform.generation_validation'::regclass
          AND confrelid='platform.generation_catchup'::regclass LOOP
        EXECUTE format('ALTER TABLE platform.generation_validation DROP CONSTRAINT %I',fk.conname);
      END LOOP; END $$""")
    op.execute("ALTER TABLE platform.generation_catchup DROP CONSTRAINT generation_catchup_pkey")
    op.execute(
        "ALTER TABLE platform.generation_validation DROP CONSTRAINT generation_validation_pkey"
    )
    op.execute("DROP INDEX platform.generation_validation_plan_lookup")
    for table, identity in (
        ("generation_catchup", "catchup_id"),
        ("generation_validation", "validation_id"),
    ):
        op.execute(f"""ALTER TABLE platform.{table}
          ADD PRIMARY KEY (placement_bucket,tenant_id,generation_id,{identity}),
          ADD UNIQUE (tenant_id,generation_id,attempt_number),
          ADD UNIQUE (tenant_id,{identity}),
          ADD FOREIGN KEY (placement_bucket,tenant_id,generation_id,supersedes_id)
            REFERENCES platform.{table}(placement_bucket,tenant_id,generation_id,{identity})
            ON DELETE RESTRICT""")
        op.execute(f"""CREATE UNIQUE INDEX {table}_current
          ON platform.{table}(placement_bucket,tenant_id,generation_id) WHERE is_current""")
    op.execute("""ALTER TABLE platform.generation_validation
      ALTER COLUMN catchup_id SET NOT NULL,
      ADD FOREIGN KEY (placement_bucket,tenant_id,generation_id,catchup_id)
        REFERENCES platform.generation_catchup(placement_bucket,tenant_id,generation_id,catchup_id)
        ON DELETE RESTRICT""")
    for table in ("generation_catchup", "generation_validation"):
        op.execute(f"ALTER TABLE platform.{table} RENAME TO {table}_attempt")
        op.execute(f"""CREATE VIEW platform.{table} WITH (security_invoker=true) AS
          SELECT * FROM platform.{table}_attempt WHERE is_current""")
        # Copy the inherited column privileges, without expanding worker powers.
        op.execute(f"""DO $$ DECLARE p record; BEGIN
          FOR p IN SELECT grantee,privilege_type,column_name FROM information_schema.column_privileges
            WHERE table_schema='platform' AND table_name='{table}_attempt'
              AND grantee IN ('search_app','search_worker') LOOP
            EXECUTE format('GRANT %s(%I) ON platform.{table} TO %I',
              p.privilege_type,p.column_name,p.grantee);
          END LOOP; END $$""")
        op.execute(f"GRANT SELECT,INSERT ON platform.{table} TO search_app")
        op.execute(f"GRANT SELECT ON platform.{table} TO search_worker")
        op.execute(f"GRANT UPDATE(is_current) ON platform.{table}_attempt TO search_app")
    op.execute("""CREATE FUNCTION platform.guard_generation_attempt() RETURNS trigger
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$ DECLARE previous record; last_number bigint; identity uuid;
      terminal boolean;
      BEGIN
      IF TG_OP='UPDATE' THEN
        IF OLD.generation_plan_id IS NULL THEN RETURN NEW; END IF;
        IF ROW(NEW.attempt_number,NEW.supersedes_id) IS DISTINCT FROM
          ROW(OLD.attempt_number,OLD.supersedes_id)
          OR (NOT OLD.is_current AND NEW IS DISTINCT FROM OLD)
          OR (NEW.is_current AND NOT OLD.is_current) THEN
          RAISE EXCEPTION 'Historical attempt authority is immutable'; END IF;
        IF TG_TABLE_NAME='generation_catchup_attempt' THEN
          terminal := OLD.status IN ('caught_up','superseded','failed');
          IF NEW.catchup_id IS DISTINCT FROM OLD.catchup_id THEN
            RAISE EXCEPTION 'Catch-up identity is immutable'; END IF;
        ELSE
          terminal := OLD.status IN ('validated','stale','superseded','failed');
          IF ROW(NEW.catchup_id,NEW.serving_fence) IS DISTINCT FROM
            ROW(OLD.catchup_id,OLD.serving_fence) THEN
            RAISE EXCEPTION 'Validation chain is immutable'; END IF;
        END IF;
        IF terminal AND (to_jsonb(NEW)-'is_current') IS DISTINCT FROM
          (to_jsonb(OLD)-'is_current') THEN
          RAISE EXCEPTION 'Terminal attempt evidence is immutable'; END IF;
        IF NOT NEW.is_current AND (NOT terminal OR NOT OLD.is_current) THEN
          RAISE EXCEPTION 'Only terminal current attempts can relinquish authority'; END IF;
        RETURN NEW;
      END IF;
      IF NEW.status<>'pending' OR NEW.attempts<>0 OR NEW.completed_at IS NOT NULL
        OR NEW.lease_token IS NOT NULL OR NEW.lease_until IS NOT NULL OR NEW.worker_id IS NOT NULL THEN
        RAISE EXCEPTION 'New attempts require pending unleased authority'; END IF;
      IF NEW.tenant_id IS DISTINCT FROM current_setting('app.tenant_id',true)
        OR NEW.requested_by_source_id IS DISTINCT FROM current_setting('app.source_id',true) THEN
        RAISE EXCEPTION 'Attempt tenant/source context mismatch'; END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || NEW.tenant_id,0));
      EXECUTE format('SELECT max(attempt_number) FROM platform.%I WHERE tenant_id=$1 AND generation_id=$2',TG_TABLE_NAME)
        INTO last_number USING NEW.tenant_id,NEW.generation_id;
      NEW.attempt_number := COALESCE(last_number,0)+1;
      IF NOT NEW.is_current OR (NEW.attempt_number=1)<>(NEW.supersedes_id IS NULL) THEN
        RAISE EXCEPTION 'Attempt predecessor is required'; END IF;
      IF NEW.supersedes_id IS NOT NULL THEN
        IF NEW.generation_plan_id IS NULL THEN RAISE EXCEPTION 'Legacy recovery is forbidden'; END IF;
        IF TG_TABLE_NAME='generation_catchup_attempt' THEN
          SELECT * INTO previous FROM platform.generation_catchup_attempt
            WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.generation_id
              AND catchup_id=NEW.supersedes_id;
          terminal := previous.status IN ('caught_up','failed');
        ELSE
          SELECT * INTO previous FROM platform.generation_validation_attempt
            WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.generation_id
              AND validation_id=NEW.supersedes_id;
          terminal := previous.status IN ('validated','stale','failed');
        END IF;
        IF previous.attempt_number IS DISTINCT FROM last_number
          OR previous.is_current OR NOT COALESCE(terminal,false) THEN
          RAISE EXCEPTION 'Attempt predecessor is not recoverable'; END IF;
      END IF;
      IF TG_TABLE_NAME='generation_catchup_attempt' AND NEW.attempt_number>1 THEN
        UPDATE platform.search_generation SET seeding_complete=false
          WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.generation_id AND state='building';
      END IF;
      IF TG_TABLE_NAME='generation_validation_attempt' THEN
        IF NEW.catchup_id IS NULL THEN
          SELECT catchup_id INTO NEW.catchup_id FROM platform.generation_catchup
            WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.generation_id;
        END IF;
        IF NEW.generation_plan_id IS NOT NULL THEN
          NEW.serving_fence := platform.generation_cleanup_serving_fence(NEW.tenant_id);
          IF NOT EXISTS (SELECT FROM platform.generation_catchup c
            WHERE c.tenant_id=NEW.tenant_id AND c.generation_id=NEW.generation_id
              AND c.catchup_id=NEW.catchup_id AND c.status='caught_up') THEN
            RAISE EXCEPTION 'Validation must bind current catch-up'; END IF;
        END IF;
      END IF;
      RETURN NEW; END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.guard_generation_attempt FROM PUBLIC")
    for table in ("generation_catchup", "generation_validation"):
        op.execute(f"""CREATE TRIGGER aa_guard_generation_attempt BEFORE INSERT OR UPDATE
          ON platform.{table}_attempt FOR EACH ROW EXECUTE FUNCTION platform.guard_generation_attempt()""")
    op.execute("""ALTER TABLE platform.plan_generation_activation
      DROP CONSTRAINT plan_generation_activation_tenant_id_generation_plan_id_key,
      DROP CONSTRAINT plan_generation_activation_tenant_id_generation_id_key,
      ADD COLUMN attempt_number bigint NOT NULL DEFAULT 1 CHECK (attempt_number>0),
      ADD COLUMN supersedes_id uuid,
      ADD COLUMN is_current boolean NOT NULL DEFAULT true,
      ADD UNIQUE (tenant_id,generation_id,attempt_number),
      ADD UNIQUE (tenant_id,generation_id,generation_activation_id),
      ADD FOREIGN KEY (tenant_id,generation_id,supersedes_id)
        REFERENCES platform.plan_generation_activation(tenant_id,generation_id,generation_activation_id)""")
    op.execute("""CREATE UNIQUE INDEX plan_activation_current
      ON platform.plan_generation_activation(tenant_id,generation_id) WHERE is_current""")
    op.execute("""CREATE UNIQUE INDEX plan_activation_plan_current
      ON platform.plan_generation_activation(tenant_id,generation_plan_id) WHERE is_current""")
    op.execute(
        "ALTER TABLE platform.plan_generation_activation RENAME TO plan_generation_activation_attempt"
    )
    op.execute("""CREATE VIEW platform.plan_generation_activation WITH (security_invoker=true) AS
      SELECT * FROM platform.plan_generation_activation_attempt WHERE is_current""")
    op.execute("""DO $$ DECLARE p record; BEGIN
      FOR p IN SELECT grantee,privilege_type,column_name FROM information_schema.column_privileges
        WHERE table_schema='platform' AND table_name='plan_generation_activation_attempt'
          AND grantee IN ('search_app','search_worker') LOOP
        EXECUTE format('GRANT %s(%I) ON platform.plan_generation_activation TO %I',
          p.privilege_type,p.column_name,p.grantee);
      END LOOP; END $$""")
    op.execute("GRANT SELECT,INSERT ON platform.plan_generation_activation TO search_app")
    op.execute("GRANT SELECT ON platform.plan_generation_activation TO search_worker")
    op.execute(
        "GRANT UPDATE(is_current) ON platform.plan_generation_activation_attempt TO search_app"
    )
    op.execute("""CREATE FUNCTION platform.guard_activation_attempt() RETURNS trigger LANGUAGE plpgsql AS $$
      DECLARE previous record; last_number bigint;
      BEGIN
      IF TG_OP='UPDATE' THEN
        IF ROW(NEW.attempt_number,NEW.supersedes_id) IS DISTINCT FROM ROW(OLD.attempt_number,OLD.supersedes_id)
          OR (NOT OLD.is_current AND NEW IS DISTINCT FROM OLD)
          OR (OLD.status IN ('active','failed','invalidated') AND
            (to_jsonb(NEW)-'is_current') IS DISTINCT FROM (to_jsonb(OLD)-'is_current'))
          OR (NOT NEW.is_current AND OLD.status NOT IN ('failed','invalidated')) THEN
          RAISE EXCEPTION 'Activation attempt evidence is immutable'; END IF;
        RETURN NEW;
      END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || NEW.tenant_id,0));
      SELECT max(attempt_number) INTO last_number FROM platform.plan_generation_activation_attempt
        WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.generation_id;
      NEW.attempt_number := COALESCE(last_number,0)+1;
      IF NOT NEW.is_current OR (NEW.attempt_number=1)<>(NEW.supersedes_id IS NULL) THEN
        RAISE EXCEPTION 'Activation predecessor is required'; END IF;
      IF NEW.supersedes_id IS NOT NULL THEN
        SELECT * INTO previous FROM platform.plan_generation_activation_attempt
          WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.generation_id
            AND generation_activation_id=NEW.supersedes_id;
        IF previous.attempt_number IS DISTINCT FROM last_number OR previous.is_current
          OR previous.status NOT IN ('invalidated','failed') OR previous.validation_id=NEW.validation_id THEN
          RAISE EXCEPTION 'Fresh activation requires a new applicable validation'; END IF;
      END IF;
      IF NOT EXISTS (SELECT FROM platform.generation_validation v
        JOIN platform.generation_catchup c USING (placement_bucket,tenant_id,generation_id)
        WHERE v.tenant_id=NEW.tenant_id AND v.generation_id=NEW.generation_id
          AND v.validation_id=NEW.validation_id AND v.catchup_id=c.catchup_id
          AND v.readiness_result='passed' AND c.status='caught_up'
          AND v.serving_fence=NEW.expected_serving_fence) THEN
        RAISE EXCEPTION 'Activation requires the current recovery chain'; END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER aa_guard_activation_attempt BEFORE INSERT OR UPDATE
      ON platform.plan_generation_activation_attempt FOR EACH ROW
      EXECUTE FUNCTION platform.guard_activation_attempt()""")
    # Lifecycle state extension is additive. Existing retained retirement stays intact.
    op.execute(
        "ALTER TABLE platform.search_generation DROP CONSTRAINT search_generation_state_check"
    )
    op.execute("""ALTER TABLE platform.search_generation ADD CONSTRAINT search_generation_state_check
      CHECK (state IN ('creating','building','active','retained','retired','abandoned'))""")
    op.execute("""CREATE TABLE platform.generation_abandonment (
      placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,
      abandonment_id uuid NOT NULL, generation_plan_id text NOT NULL,physical_index text NOT NULL,
      generation_snapshot jsonb NOT NULL,result_generation_version bigint NOT NULL,
      result_generation_epoch bigint NOT NULL,reason text NOT NULL CHECK
        (reason IN ('operator_stopped','plan_inapplicable','intent_superseded','provenance_invalid')),
      expected_serving_fence text NOT NULL,requested_principal_id text NOT NULL,
      requested_source_id text NOT NULL,requested_request_id text NOT NULL,
      abandoned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (placement_bucket,tenant_id,generation_id),
      UNIQUE (tenant_id,abandonment_id),
      UNIQUE (placement_bucket,tenant_id,generation_id,abandonment_id),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      FOREIGN KEY (tenant_id,generation_plan_id) REFERENCES platform.generation_plan,
      CHECK (generation_snapshot->>'state' IN ('creating','building')),
      CHECK (generation_snapshot->>'activated_at' IS NULL),
      CHECK (generation_snapshot->>'retained_at' IS NULL),
      CHECK (result_generation_version=(generation_snapshot->>'version')::bigint+1),
      CHECK (result_generation_epoch=(generation_snapshot->>'epoch')::bigint+1))""")
    op.execute("ALTER TABLE platform.generation_abandonment ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_abandonment FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY abandonment_app ON platform.generation_abandonment FOR SELECT
      TO search_app USING (tenant_id=current_setting('app.tenant_id',true)
        AND requested_source_id=current_setting('app.source_id',true))""")
    op.execute("""CREATE POLICY abandonment_worker ON platform.generation_abandonment FOR SELECT
      TO search_worker USING (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT SELECT ON platform.generation_abandonment TO search_app,search_worker")
    op.execute("""CREATE TRIGGER guard_abandonment_evidence BEFORE UPDATE
      ON platform.generation_abandonment FOR EACH ROW
      EXECUTE FUNCTION platform.guard_retirement_evidence()""")
    op.execute("""CREATE FUNCTION platform.guard_abandoned_generation() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      IF OLD.state='abandoned' AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Abandoned generation is terminal'; END IF;
      IF NEW.state='abandoned' AND OLD.state<>'abandoned' THEN
        IF OLD.state NOT IN ('creating','building') OR OLD.activated_at IS NOT NULL
          OR OLD.retained_at IS NOT NULL OR NOT EXISTS (
            SELECT FROM platform.generation_abandonment a WHERE a.tenant_id=OLD.tenant_id
              AND a.generation_id=OLD.generation_id AND a.generation_snapshot=to_jsonb(OLD)
              AND a.result_generation_version=NEW.version AND a.result_generation_epoch=NEW.epoch)
        THEN RAISE EXCEPTION 'Abandonment requires exact never-served authority'; END IF;
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_abandoned_generation BEFORE UPDATE ON platform.search_generation
      FOR EACH ROW EXECUTE FUNCTION platform.guard_abandoned_generation()""")
    op.execute(GENERATION_GUARD)
    op.execute(ABANDON)
    op.execute("REVOKE ALL ON FUNCTION platform.commit_generation_abandonment FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.commit_generation_abandonment TO search_app")
    # Task 15 remains the only physical deletion workflow.
    op.execute("ALTER TABLE platform.generation_cleanup ALTER COLUMN retirement_id DROP NOT NULL")
    op.execute("""DO $$ DECLARE fk record; BEGIN
      FOR fk IN SELECT conname FROM pg_constraint WHERE conrelid='platform.generation_cleanup'::regclass
        AND confrelid='platform.generation_retirement'::regclass
        AND array_length(conkey,1)=3 LOOP
        EXECUTE format('ALTER TABLE platform.generation_cleanup DROP CONSTRAINT %I',fk.conname);
      END LOOP; END $$""")
    op.execute("""ALTER TABLE platform.generation_cleanup ADD COLUMN abandonment_id uuid,
      ADD FOREIGN KEY (placement_bucket,tenant_id,generation_id,abandonment_id)
        REFERENCES platform.generation_abandonment(placement_bucket,tenant_id,generation_id,abandonment_id),
      ADD CHECK (num_nonnulls(retirement_id,abandonment_id)=1)""")
    op.execute(ELIGIBLE)
    op.execute(CLEANUP_GUARD)


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.generation_abandonment)
      OR EXISTS (SELECT FROM platform.generation_catchup_attempt WHERE generation_plan_id IS NOT NULL)
      OR EXISTS (SELECT FROM platform.generation_validation_attempt WHERE generation_plan_id IS NOT NULL)
      OR EXISTS (SELECT FROM platform.plan_generation_activation_attempt WHERE generation_plan_id IS NOT NULL)
      THEN RAISE EXCEPTION 'Retain recovery and abandonment evidence'; END IF; END $$""")
    op.execute(OLD_GENERATION_GUARD.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute(OLD_ELIGIBLE.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute(OLD_CLEANUP_GUARD.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute("ALTER TABLE platform.generation_cleanup DROP COLUMN abandonment_id")
    op.execute("ALTER TABLE platform.generation_cleanup ALTER COLUMN retirement_id SET NOT NULL")
    op.execute("""ALTER TABLE platform.generation_cleanup ADD FOREIGN KEY
      (placement_bucket,tenant_id,generation_id) REFERENCES platform.generation_retirement""")
    op.execute("DROP FUNCTION platform.commit_generation_abandonment")
    op.execute("DROP TRIGGER guard_abandoned_generation ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_abandoned_generation()")
    op.execute("DROP TABLE platform.generation_abandonment")
    op.execute(
        "ALTER TABLE platform.search_generation DROP CONSTRAINT search_generation_state_check"
    )
    op.execute("""ALTER TABLE platform.search_generation ADD CONSTRAINT search_generation_state_check
      CHECK (state IN ('creating','building','active','retained','retired'))""")
    op.execute("""DO $$ DECLARE fk record; BEGIN
      FOR fk IN SELECT conname FROM pg_constraint
        WHERE conrelid='platform.generation_validation_attempt'::regclass
          AND confrelid='platform.generation_catchup_attempt'::regclass LOOP
        EXECUTE format('ALTER TABLE platform.generation_validation_attempt DROP CONSTRAINT %I',fk.conname);
      END LOOP; END $$""")
    for table in ("generation_catchup", "generation_validation"):
        op.execute(f"DROP VIEW platform.{table}")
        op.execute(f"DROP TRIGGER aa_guard_generation_attempt ON platform.{table}_attempt")
        op.execute(f"ALTER TABLE platform.{table}_attempt RENAME TO {table}")
        op.execute(f"ALTER TABLE platform.{table} DROP COLUMN supersedes_id")
        op.execute(f"ALTER TABLE platform.{table} DROP CONSTRAINT {table}_pkey")
        op.execute(f"DROP INDEX platform.{table}_current")
        op.execute(f"""ALTER TABLE platform.{table} DROP COLUMN attempt_number,
          DROP COLUMN is_current""")
        op.execute(
            f"ALTER TABLE platform.{table} ADD PRIMARY KEY (placement_bucket,tenant_id,generation_id)"
        )
    op.execute(
        "ALTER TABLE platform.generation_validation DROP COLUMN catchup_id,DROP COLUMN serving_fence"
    )
    op.execute("ALTER TABLE platform.generation_catchup DROP COLUMN catchup_id")
    op.execute("""ALTER TABLE platform.generation_validation ADD FOREIGN KEY
      (placement_bucket,tenant_id,generation_id) REFERENCES platform.generation_catchup""")
    op.execute("""CREATE UNIQUE INDEX generation_validation_plan_lookup
      ON platform.generation_validation(tenant_id,generation_plan_id) WHERE generation_plan_id IS NOT NULL""")
    op.execute("DROP VIEW platform.plan_generation_activation")
    op.execute(
        "DROP TRIGGER aa_guard_activation_attempt ON platform.plan_generation_activation_attempt"
    )
    op.execute("DROP FUNCTION platform.guard_activation_attempt()")
    op.execute(
        "ALTER TABLE platform.plan_generation_activation_attempt RENAME TO plan_generation_activation"
    )
    op.execute("DROP INDEX platform.plan_activation_current")
    op.execute("DROP INDEX platform.plan_activation_plan_current")
    op.execute("""ALTER TABLE platform.plan_generation_activation DROP COLUMN attempt_number,
      DROP COLUMN supersedes_id,DROP COLUMN is_current,
      ADD UNIQUE (tenant_id,generation_plan_id),ADD UNIQUE (tenant_id,generation_id)""")
    op.execute("DROP FUNCTION platform.guard_generation_attempt()")
