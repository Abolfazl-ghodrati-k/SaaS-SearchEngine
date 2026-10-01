"""Durable, fenced rollback to one retained plan-bound generation."""

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def _generation_guard() -> None:
    op.execute("""CREATE FUNCTION platform.guard_generation_transition() RETURNS trigger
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
      RETURN NEW; END $$""")


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.generation_rollback (
      placement_bucket smallint NOT NULL,
      tenant_id text NOT NULL,
      rollback_id uuid NOT NULL,
      target_generation_id uuid NOT NULL,
      target_generation_version bigint NOT NULL CHECK (target_generation_version>0),
      target_generation_epoch bigint NOT NULL CHECK (target_generation_epoch>0),
      target_generation_activated_at timestamptz NOT NULL,
      target_physical_index text NOT NULL,
      target_schema_version text NOT NULL CHECK (target_schema_version='title-index-v1'),
      generation_plan_id text NOT NULL,
      registry_id text NOT NULL,
      registry_revision bigint NOT NULL CHECK (registry_revision>0),
      compilation_id text NOT NULL,
      compiled_semantic_digest text NOT NULL
        CHECK (compiled_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      index_contract_digest text NOT NULL
        CHECK (index_contract_digest ~ '^sha256:[0-9a-f]{64}$'),
      prior_activation_id uuid NOT NULL,
      prior_activation_serving_version bigint NOT NULL
        CHECK (prior_activation_serving_version>0),
      source_generation_id uuid NOT NULL,
      source_generation_version bigint NOT NULL CHECK (source_generation_version>0),
      source_generation_epoch bigint NOT NULL CHECK (source_generation_epoch>0),
      source_generation_activated_at timestamptz NOT NULL,
      expected_serving_fence text NOT NULL
        CHECK (expected_serving_fence ~ '^sha256:[0-9a-f]{64}$'),
      applicability_boundary jsonb NOT NULL
        CHECK (jsonb_typeof(applicability_boundary)='array'),
      applicability_digest text NOT NULL
        CHECK (applicability_digest ~ '^sha256:[0-9a-f]{64}$'),
      requested_principal_id text NOT NULL,
      requested_source_id text NOT NULL,
      requested_request_id text NOT NULL,
      status text NOT NULL DEFAULT 'pending' CHECK
        (status IN ('pending','rolling_back','retry_wait','rolled_back','invalidated','failed')),
      phase text NOT NULL DEFAULT 'scan' CHECK
        (phase IN ('scan','drain','commit','done')),
      scope_index integer NOT NULL DEFAULT 0 CHECK (scope_index>=0),
      cursor_item_id text NOT NULL DEFAULT '',
      batch_size integer NOT NULL DEFAULT 100 CHECK (batch_size BETWEEN 1 AND 1000),
      processed_count bigint NOT NULL DEFAULT 0 CHECK (processed_count>=0),
      enqueued_count bigint NOT NULL DEFAULT 0 CHECK (enqueued_count>=0),
      requirement_update_count bigint NOT NULL DEFAULT 0
        CHECK (requirement_update_count>=0),
      worker_id text,lease_token uuid,lease_until timestamptz,
      attempts bigint NOT NULL DEFAULT 0 CHECK (attempts>=0),
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      last_error_code text,
      index_verified_at timestamptz,
      result_source_generation_version bigint
        CHECK (result_source_generation_version>0),
      result_target_generation_version bigint
        CHECK (result_target_generation_version>0),
      result_serving_fence text
        CHECK (result_serving_fence ~ '^sha256:[0-9a-f]{64}$'),
      requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      started_at timestamptz,
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      completed_at timestamptz,
      PRIMARY KEY (placement_bucket,tenant_id,rollback_id),
      UNIQUE (rollback_id),
      FOREIGN KEY (placement_bucket,tenant_id,target_generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      FOREIGN KEY (placement_bucket,tenant_id,source_generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      FOREIGN KEY (tenant_id,generation_plan_id)
        REFERENCES platform.generation_plan ON DELETE RESTRICT,
      FOREIGN KEY (tenant_id,prior_activation_id)
        REFERENCES platform.plan_generation_activation
          (tenant_id,generation_activation_id) ON DELETE RESTRICT,
      CHECK (target_generation_id<>source_generation_id),
      CHECK ((status='rolling_back' AND worker_id IS NOT NULL
          AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
        OR (status<>'rolling_back' AND worker_id IS NULL
          AND lease_token IS NULL AND lease_until IS NULL)),
      CHECK ((status IN ('rolled_back','invalidated','failed'))=(completed_at IS NOT NULL)),
      CHECK ((status='rolled_back')=(result_source_generation_version IS NOT NULL)),
      CHECK ((status='rolled_back')=(result_target_generation_version IS NOT NULL)),
      CHECK ((status='rolled_back')=(result_serving_fence IS NOT NULL)),
      CHECK ((status IN ('rolled_back','invalidated','failed'))=(phase='done'))
    )""")
    op.execute("""CREATE INDEX generation_rollback_due
      ON platform.generation_rollback (tenant_id,next_attempt_at,requested_at,rollback_id)
      WHERE status IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX generation_rollback_expired
      ON platform.generation_rollback (tenant_id,lease_until,rollback_id)
      WHERE status='rolling_back'""")

    op.execute("""CREATE FUNCTION platform.guard_generation_rollback()
      RETURNS trigger LANGUAGE plpgsql AS $$
      DECLARE target record; source record; activation record;
      BEGIN
      IF TG_OP='UPDATE' THEN
        IF OLD.status IN ('rolled_back','invalidated','failed')
          AND NEW IS DISTINCT FROM OLD
        THEN RAISE EXCEPTION 'Terminal rollback evidence is immutable'; END IF;
        IF ROW(NEW.placement_bucket,NEW.tenant_id,NEW.rollback_id,
            NEW.target_generation_id,NEW.target_generation_version,
            NEW.target_generation_epoch,NEW.target_generation_activated_at,
            NEW.target_physical_index,NEW.target_schema_version,NEW.generation_plan_id,
            NEW.registry_id,NEW.registry_revision,NEW.compilation_id,
            NEW.compiled_semantic_digest,NEW.index_contract_digest,
            NEW.prior_activation_id,NEW.prior_activation_serving_version,
            NEW.source_generation_id,NEW.source_generation_version,
            NEW.source_generation_epoch,NEW.source_generation_activated_at,
            NEW.expected_serving_fence,NEW.applicability_boundary,
            NEW.applicability_digest,NEW.requested_principal_id,
            NEW.requested_source_id,NEW.requested_request_id,NEW.requested_at)
          IS DISTINCT FROM
          ROW(OLD.placement_bucket,OLD.tenant_id,OLD.rollback_id,
            OLD.target_generation_id,OLD.target_generation_version,
            OLD.target_generation_epoch,OLD.target_generation_activated_at,
            OLD.target_physical_index,OLD.target_schema_version,OLD.generation_plan_id,
            OLD.registry_id,OLD.registry_revision,OLD.compilation_id,
            OLD.compiled_semantic_digest,OLD.index_contract_digest,
            OLD.prior_activation_id,OLD.prior_activation_serving_version,
            OLD.source_generation_id,OLD.source_generation_version,
            OLD.source_generation_epoch,OLD.source_generation_activated_at,
            OLD.expected_serving_fence,OLD.applicability_boundary,
            OLD.applicability_digest,OLD.requested_principal_id,
            OLD.requested_source_id,OLD.requested_request_id,OLD.requested_at)
        THEN RAISE EXCEPTION 'Rollback identity, provenance, and applicability are immutable';
        END IF;
        IF NOT (OLD.status=NEW.status
          OR (OLD.status IN ('pending','retry_wait') AND NEW.status='rolling_back')
          OR (OLD.status='rolling_back' AND NEW.status IN
            ('pending','retry_wait','rolled_back','invalidated','failed')))
        THEN RAISE EXCEPTION 'Invalid rollback transition'; END IF;
        IF NEW.status='rolled_back' AND
          (NEW.result_source_generation_version<>NEW.source_generation_version+1
           OR NEW.result_target_generation_version<>NEW.target_generation_version+1
           OR NEW.index_verified_at IS NULL)
        THEN RAISE EXCEPTION 'Completed rollback evidence is incoherent'; END IF;
        RETURN NEW;
      END IF;

      PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || NEW.tenant_id,0));
      SELECT * INTO target FROM platform.search_generation
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.target_generation_id);
      SELECT * INTO source FROM platform.search_generation
        WHERE tenant_id=NEW.tenant_id AND generation_id=NEW.source_generation_id;
      SELECT * INTO activation FROM platform.plan_generation_activation
        WHERE tenant_id=NEW.tenant_id
          AND generation_activation_id=NEW.prior_activation_id;
      IF NEW.status<>'pending' OR NEW.phase<>'scan' OR NEW.attempts<>0
        OR target.state<>'retained' OR target.generation_plan_id IS NULL
        OR target.version IS DISTINCT FROM NEW.target_generation_version
        OR target.epoch IS DISTINCT FROM NEW.target_generation_epoch
        OR target.activated_at IS DISTINCT FROM NEW.target_generation_activated_at
        OR target.physical_index IS DISTINCT FROM NEW.target_physical_index
        OR target.schema_version IS DISTINCT FROM NEW.target_schema_version
        OR target.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR target.registry_id IS DISTINCT FROM NEW.registry_id
        OR target.target_registry_revision IS DISTINCT FROM NEW.registry_revision
        OR target.compilation_id IS DISTINCT FROM NEW.compilation_id
        OR target.compiled_semantic_digest IS DISTINCT FROM NEW.compiled_semantic_digest
        OR source.state<>'active'
        OR source.version IS DISTINCT FROM NEW.source_generation_version
        OR source.epoch IS DISTINCT FROM NEW.source_generation_epoch
        OR source.activated_at IS DISTINCT FROM NEW.source_generation_activated_at
        OR activation.status<>'active'
        OR activation.generation_id IS DISTINCT FROM NEW.target_generation_id
        OR activation.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR activation.registry_id IS DISTINCT FROM NEW.registry_id
        OR activation.registry_revision IS DISTINCT FROM NEW.registry_revision
        OR activation.compilation_id IS DISTINCT FROM NEW.compilation_id
        OR activation.compiled_semantic_digest IS DISTINCT FROM NEW.compiled_semantic_digest
        OR activation.physical_index IS DISTINCT FROM NEW.target_physical_index
        OR activation.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
        OR activation.serving_generation_version IS DISTINCT FROM
          NEW.prior_activation_serving_version
      THEN RAISE EXCEPTION 'Rollback provenance or serving source is incoherent'; END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_rollback
      BEFORE INSERT OR UPDATE ON platform.generation_rollback
      FOR EACH ROW EXECUTE FUNCTION platform.guard_generation_rollback()""")

    op.execute("ALTER TABLE platform.generation_rollback ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_rollback FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY generation_rollback_app ON platform.generation_rollback
      TO search_app USING (tenant_id=current_setting('app.tenant_id',true)
        AND requested_source_id=current_setting('app.source_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true)
        AND requested_source_id=current_setting('app.source_id',true))""")
    op.execute("""CREATE POLICY generation_rollback_worker ON platform.generation_rollback
      TO search_worker USING (tenant_id=current_setting('app.tenant_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT SELECT,INSERT ON platform.generation_rollback TO search_app")
    op.execute("GRANT SELECT ON platform.generation_rollback TO search_worker")
    op.execute("""GRANT UPDATE(status,phase,scope_index,cursor_item_id,processed_count,
      enqueued_count,requirement_update_count,worker_id,lease_token,lease_until,attempts,
      next_attempt_at,last_error_code,index_verified_at,result_source_generation_version,
      result_target_generation_version,result_serving_fence,started_at,updated_at,completed_at)
      ON platform.generation_rollback TO search_worker""")

    op.execute("DROP TRIGGER guard_generation_transition ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_transition()")
    _generation_guard()
    op.execute("""CREATE TRIGGER guard_generation_transition BEFORE UPDATE
      ON platform.search_generation FOR EACH ROW
      EXECUTE FUNCTION platform.guard_generation_transition()""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.generation_rollback) THEN
      RAISE EXCEPTION 'Retain immutable generation rollback evidence'; END IF; END $$""")
    op.execute("DROP TRIGGER guard_generation_transition ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_transition()")
    op.execute("DROP TRIGGER guard_generation_rollback ON platform.generation_rollback")
    op.execute("DROP FUNCTION platform.guard_generation_rollback()")
    op.execute("REVOKE ALL ON platform.generation_rollback FROM search_app,search_worker")
    op.execute("DROP TABLE platform.generation_rollback")

    # Restore the Task 12 guard without weakening its activation lease rules.
    op.execute("""CREATE FUNCTION platform.guard_generation_transition() RETURNS trigger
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
                (OLD.state='retained' AND NEW.state='retired'))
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
                AND a.lease_until>clock_timestamp()) INTO authorized;
          END IF;
          IF NOT authorized THEN
            RAISE EXCEPTION 'Worker lacks a live plan activation lease'; END IF;
        END IF;
        IF NEW.version<>OLD.version+1 OR NEW.epoch<>OLD.epoch+
          (CASE WHEN NEW.state='retired' THEN 1 ELSE 0 END)
        THEN RAISE EXCEPTION 'Generation version or epoch mismatch'; END IF;
      ELSIF NEW.version<>OLD.version OR NEW.epoch<>OLD.epoch THEN
        RAISE EXCEPTION 'Generation version requires a lifecycle transition';
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_transition BEFORE UPDATE
      ON platform.search_generation FOR EACH ROW
      EXECUTE FUNCTION platform.guard_generation_transition()""")
