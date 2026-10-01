"""Durable plan-bound activation of one validated serving generation."""

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.plan_generation_activation (
      placement_bucket smallint NOT NULL,
      tenant_id text NOT NULL,
      generation_activation_id uuid NOT NULL,
      generation_id uuid NOT NULL,
      generation_plan_id text NOT NULL,
      activation_intent_id text NOT NULL,
      registry_id text NOT NULL,
      registry_revision bigint NOT NULL CHECK (registry_revision>0),
      compilation_id text NOT NULL,
      compiled_semantic_digest text NOT NULL
        CHECK (compiled_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      physical_index text NOT NULL,
      generation_version bigint NOT NULL CHECK (generation_version>0),
      generation_epoch bigint NOT NULL CHECK (generation_epoch>0),
      schema_version text NOT NULL CHECK (schema_version='title-index-v1'),
      index_contract_digest text NOT NULL
        CHECK (index_contract_digest ~ '^sha256:[0-9a-f]{64}$'),
      rebuild_baseline_digest text NOT NULL
        CHECK (rebuild_baseline_digest ~ '^sha256:[0-9a-f]{64}$'),
      catchup_target_digest text NOT NULL
        CHECK (catchup_target_digest ~ '^sha256:[0-9a-f]{64}$'),
      validation_id uuid NOT NULL,
      observation_digest text NOT NULL
        CHECK (observation_digest ~ '^sha256:[0-9a-f]{64}$'),
      validation_completed_at timestamptz NOT NULL,
      expected_serving_fence text NOT NULL
        CHECK (expected_serving_fence ~ '^sha256:[0-9a-f]{64}$'),
      previous_generation_id uuid,
      previous_generation_version bigint CHECK (previous_generation_version>0),
      previous_generation_epoch bigint CHECK (previous_generation_epoch>0),
      previous_generation_activated_at timestamptz,
      requested_principal_id text NOT NULL,
      requested_source_id text NOT NULL,
      requested_request_id text NOT NULL,
      status text NOT NULL DEFAULT 'pending' CHECK
        (status IN ('pending','activating','retry_wait','active','invalidated','failed')),
      worker_id text,lease_token uuid,lease_until timestamptz,
      attempts bigint NOT NULL DEFAULT 0 CHECK (attempts>=0),
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      last_error_code text,
      serving_generation_version bigint CHECK (serving_generation_version>0),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      activated_at timestamptz,
      PRIMARY KEY (placement_bucket,tenant_id,generation_activation_id),
      UNIQUE (tenant_id,generation_activation_id),
      UNIQUE (tenant_id,generation_plan_id),
      UNIQUE (tenant_id,generation_id),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      FOREIGN KEY (tenant_id,generation_plan_id)
        REFERENCES platform.generation_plan ON DELETE RESTRICT,
      FOREIGN KEY (tenant_id,validation_id)
        REFERENCES platform.generation_validation(tenant_id,validation_id) ON DELETE RESTRICT,
      FOREIGN KEY (placement_bucket,tenant_id,previous_generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      CHECK ((previous_generation_id IS NULL AND previous_generation_version IS NULL
          AND previous_generation_epoch IS NULL AND previous_generation_activated_at IS NULL)
        OR (previous_generation_id IS NOT NULL AND previous_generation_version IS NOT NULL
          AND previous_generation_epoch IS NOT NULL
          AND previous_generation_activated_at IS NOT NULL)),
      CHECK ((status='activating' AND worker_id IS NOT NULL AND lease_token IS NOT NULL
          AND lease_until IS NOT NULL)
        OR (status<>'activating' AND worker_id IS NULL AND lease_token IS NULL
          AND lease_until IS NULL)),
      CHECK ((status='active')=(activated_at IS NOT NULL)),
      CHECK ((status='active')=(serving_generation_version IS NOT NULL))
    )""")
    op.execute("""CREATE INDEX plan_generation_activation_due
      ON platform.plan_generation_activation (tenant_id,next_attempt_at,created_at)
      WHERE status IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX plan_generation_activation_expired
      ON platform.plan_generation_activation (tenant_id,lease_until)
      WHERE status='activating'""")

    op.execute("""CREATE FUNCTION platform.guard_plan_generation_activation()
      RETURNS trigger LANGUAGE plpgsql AS $$
      DECLARE generation record; plan record; validation record; construction record;
        rebuild record; catchup record; current_serving record;
      BEGIN
      IF TG_OP='UPDATE' THEN
        IF ROW(NEW.placement_bucket,NEW.tenant_id,NEW.generation_activation_id,
            NEW.generation_id,NEW.generation_plan_id,NEW.activation_intent_id,
            NEW.registry_id,NEW.registry_revision,NEW.compilation_id,
            NEW.compiled_semantic_digest,NEW.physical_index,NEW.generation_version,
            NEW.generation_epoch,NEW.schema_version,NEW.index_contract_digest,
            NEW.rebuild_baseline_digest,NEW.catchup_target_digest,NEW.validation_id,
            NEW.observation_digest,NEW.validation_completed_at,NEW.expected_serving_fence,
            NEW.previous_generation_id,NEW.previous_generation_version,
            NEW.previous_generation_epoch,NEW.previous_generation_activated_at,
            NEW.requested_principal_id,NEW.requested_source_id,NEW.requested_request_id,
            NEW.created_at)
          IS DISTINCT FROM
          ROW(OLD.placement_bucket,OLD.tenant_id,OLD.generation_activation_id,
            OLD.generation_id,OLD.generation_plan_id,OLD.activation_intent_id,
            OLD.registry_id,OLD.registry_revision,OLD.compilation_id,
            OLD.compiled_semantic_digest,OLD.physical_index,OLD.generation_version,
            OLD.generation_epoch,OLD.schema_version,OLD.index_contract_digest,
            OLD.rebuild_baseline_digest,OLD.catchup_target_digest,OLD.validation_id,
            OLD.observation_digest,OLD.validation_completed_at,OLD.expected_serving_fence,
            OLD.previous_generation_id,OLD.previous_generation_version,
            OLD.previous_generation_epoch,OLD.previous_generation_activated_at,
            OLD.requested_principal_id,OLD.requested_source_id,OLD.requested_request_id,
            OLD.created_at)
        THEN RAISE EXCEPTION 'Plan activation identity and authorization evidence are immutable';
        END IF;
        IF NOT (OLD.status=NEW.status
          OR (OLD.status IN ('pending','retry_wait') AND NEW.status='activating')
          OR (OLD.status='activating' AND NEW.status IN
            ('active','retry_wait','invalidated','failed')))
        THEN RAISE EXCEPTION 'Invalid plan activation transition'; END IF;
        IF NEW.status='active' AND
          (NEW.serving_generation_version<>NEW.generation_version+1
           OR NEW.activated_at IS NULL)
        THEN RAISE EXCEPTION 'Active serving evidence is incoherent'; END IF;
        RETURN NEW;
      END IF;

      PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || NEW.tenant_id,0));
      SELECT * INTO generation FROM platform.search_generation
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      SELECT * INTO plan FROM platform.generation_plan
        WHERE tenant_id=NEW.tenant_id AND plan_id=NEW.generation_plan_id;
      SELECT * INTO validation FROM platform.generation_validation
        WHERE tenant_id=NEW.tenant_id AND validation_id=NEW.validation_id;
      SELECT * INTO construction FROM platform.generation_index_construction
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      SELECT * INTO rebuild FROM platform.generation_rebuild
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      SELECT * INTO catchup FROM platform.generation_catchup
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      SELECT * INTO current_serving FROM platform.search_generation
        WHERE tenant_id=NEW.tenant_id AND state='active';

      IF NEW.status<>'pending' OR NEW.attempts<>0 OR NEW.activated_at IS NOT NULL
        OR NEW.serving_generation_version IS NOT NULL
        OR generation.state<>'building' OR NOT generation.seeding_complete
        OR generation.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR generation.activation_id IS DISTINCT FROM NEW.activation_intent_id
        OR generation.registry_id IS DISTINCT FROM NEW.registry_id
        OR generation.target_registry_revision IS DISTINCT FROM NEW.registry_revision
        OR generation.compilation_id IS DISTINCT FROM NEW.compilation_id
        OR generation.compiled_semantic_digest IS DISTINCT FROM NEW.compiled_semantic_digest
        OR generation.physical_index IS DISTINCT FROM NEW.physical_index
        OR generation.version IS DISTINCT FROM NEW.generation_version
        OR generation.epoch IS DISTINCT FROM NEW.generation_epoch
        OR generation.schema_version IS DISTINCT FROM NEW.schema_version
        OR plan.registry_id IS DISTINCT FROM NEW.registry_id
        OR plan.activation_id IS DISTINCT FROM NEW.activation_intent_id
        OR plan.target_revision IS DISTINCT FROM NEW.registry_revision
        OR plan.compilation_id IS DISTINCT FROM NEW.compilation_id
        OR plan.compiled_semantic_digest IS DISTINCT FROM NEW.compiled_semantic_digest
        OR plan.serving_fence IS DISTINCT FROM NEW.expected_serving_fence
        OR validation.generation_id IS DISTINCT FROM NEW.generation_id
        OR validation.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR validation.status<>'validated' OR validation.readiness_result<>'passed'
        OR validation.physical_index IS DISTINCT FROM NEW.physical_index
        OR validation.generation_version IS DISTINCT FROM NEW.generation_version
        OR validation.generation_epoch IS DISTINCT FROM NEW.generation_epoch
        OR validation.registry_revision IS DISTINCT FROM NEW.registry_revision
        OR validation.compilation_id IS DISTINCT FROM NEW.compilation_id
        OR validation.compiled_semantic_digest IS DISTINCT FROM NEW.compiled_semantic_digest
        OR validation.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
        OR validation.rebuild_baseline_digest IS DISTINCT FROM NEW.rebuild_baseline_digest
        OR validation.catchup_target_digest IS DISTINCT FROM NEW.catchup_target_digest
        OR validation.observation_digest IS DISTINCT FROM NEW.observation_digest
        OR validation.completed_at IS DISTINCT FROM NEW.validation_completed_at
        OR construction.status<>'completed' OR construction.verified_at IS NULL
        OR construction.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
        OR rebuild.status<>'rebuilt' OR rebuild.completed_at IS NULL
        OR rebuild.baseline_digest IS DISTINCT FROM NEW.rebuild_baseline_digest
        OR rebuild.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
        OR catchup.status<>'caught_up' OR catchup.completed_at IS NULL
        OR catchup.index_verified_at IS NULL
        OR catchup.target_digest IS DISTINCT FROM NEW.catchup_target_digest
        OR catchup.rebuild_baseline_digest IS DISTINCT FROM NEW.rebuild_baseline_digest
        OR catchup.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
      THEN RAISE EXCEPTION 'Plan activation provenance is incoherent'; END IF;

      IF jsonb_array_length(validation.validation_boundary)<>
          (SELECT count(*) FROM platform.capture_generation_rebuild_boundary(
            NEW.tenant_id,NEW.requested_source_id))
        OR EXISTS (SELECT FROM jsonb_array_elements(validation.validation_boundary) d
          LEFT JOIN platform.capture_generation_rebuild_boundary(
            NEW.tenant_id,NEW.requested_source_id) c
          ON c.source_id=d->>'source_id' AND c.scope_id=d->>'scope_id'
          WHERE c.source_id IS NULL
            OR c.mutation_revision<>(d->>'mutation_revision')::bigint
            OR c.authority_generation<>(d->>'authority_generation')::bigint
            OR c.scope_epoch<>(d->>'scope_epoch')::bigint
            OR c.placement_epoch<>(d->>'placement_epoch')::bigint)
      THEN RAISE EXCEPTION 'Validation observation is no longer current'; END IF;

      IF plan.baseline_kind='bootstrap' THEN
        IF current_serving.generation_id IS NOT NULL OR NEW.previous_generation_id IS NOT NULL
          OR plan.serving_history_count<>(SELECT count(*) FROM platform.search_generation
            WHERE tenant_id=NEW.tenant_id AND activated_at IS NOT NULL)
        THEN RAISE EXCEPTION 'Plan serving fence is stale'; END IF;
      ELSIF current_serving.generation_id IS NULL
        OR ROW(current_serving.generation_id,current_serving.version,current_serving.epoch,
               current_serving.activated_at) IS DISTINCT FROM
           ROW(NEW.previous_generation_id,NEW.previous_generation_version,
               NEW.previous_generation_epoch,NEW.previous_generation_activated_at)
      THEN RAISE EXCEPTION 'Plan serving fence is stale'; END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_plan_generation_activation
      BEFORE INSERT OR UPDATE ON platform.plan_generation_activation
      FOR EACH ROW EXECUTE FUNCTION platform.guard_plan_generation_activation()""")

    op.execute("ALTER TABLE platform.plan_generation_activation ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.plan_generation_activation FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY plan_activation_app ON platform.plan_generation_activation
      TO search_app USING (tenant_id=current_setting('app.tenant_id',true)
        AND requested_source_id=current_setting('app.source_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true)
        AND requested_source_id=current_setting('app.source_id',true))""")
    op.execute("""CREATE POLICY plan_activation_worker ON platform.plan_generation_activation
      TO search_worker USING (tenant_id=current_setting('app.tenant_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT SELECT,INSERT ON platform.plan_generation_activation TO search_app")
    op.execute("GRANT SELECT ON platform.plan_generation_activation TO search_worker")
    op.execute("""GRANT UPDATE(status,worker_id,lease_token,lease_until,attempts,next_attempt_at,
      last_error_code,serving_generation_version,updated_at,activated_at)
      ON platform.plan_generation_activation TO search_worker""")
    op.execute(
        "GRANT UPDATE(activated_at,retained_at) ON platform.search_generation TO search_worker"
    )

    op.execute("DROP TRIGGER guard_generation_transition ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_transition()")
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


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.plan_generation_activation) THEN
      RAISE EXCEPTION 'Retain immutable plan-bound activation evidence'; END IF; END $$""")
    op.execute("DROP TRIGGER guard_generation_transition ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_transition()")
    op.execute(
        "REVOKE UPDATE(activated_at,retained_at) ON platform.search_generation FROM search_worker"
    )
    # Restore the 0030-0034 generation guard exactly.
    op.execute("""CREATE FUNCTION platform.guard_generation_transition() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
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
        IF current_user='search_worker' AND NOT (OLD.state='creating' AND NEW.state='building')
        THEN RAISE EXCEPTION 'Only generation control may publish or retire generations'; END IF;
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
    op.execute("REVOKE ALL ON platform.plan_generation_activation FROM search_app,search_worker")
    op.execute("DROP TABLE platform.plan_generation_activation")
    op.execute("DROP FUNCTION platform.guard_plan_generation_activation()")
