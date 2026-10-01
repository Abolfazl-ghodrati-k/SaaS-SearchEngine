"""Plan-bound generation identity construction without execution side effects."""

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def _generation_transition_guard() -> None:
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


def _legacy_generation_transition_guard() -> None:
    op.execute("""CREATE FUNCTION platform.guard_generation_transition() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      IF ROW(NEW.placement_bucket,NEW.tenant_id,NEW.generation_id,NEW.physical_index,NEW.schema_version)
         IS DISTINCT FROM ROW(OLD.placement_bucket,OLD.tenant_id,OLD.generation_id,OLD.physical_index,OLD.schema_version)
      THEN RAISE EXCEPTION 'Generation identity is immutable'; END IF;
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


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.generation_plan ADD CONSTRAINT
      generation_plan_construction_key UNIQUE
        (tenant_id,plan_id,registry_id,activation_id,target_revision,
         target_semantic_digest,compilation_id,compiler_version,artifact_schema_version,
         compiled_semantic_digest,planning_policy_version,transition)""")
    op.execute("""ALTER TABLE platform.search_generation
      ADD COLUMN generation_plan_id text,
      ADD COLUMN registry_id text,
      ADD COLUMN activation_id text,
      ADD COLUMN target_registry_revision bigint,
      ADD COLUMN target_registry_semantic_digest text,
      ADD COLUMN compilation_id text,
      ADD COLUMN compiler_version text,
      ADD COLUMN artifact_schema_version text,
      ADD COLUMN compiled_semantic_digest text,
      ADD COLUMN planning_policy_version text,
      ADD COLUMN planned_transition text,
      ADD COLUMN construction_principal_id text,
      ADD COLUMN construction_source_id text,
      ADD COLUMN construction_request_id text,
      ADD CONSTRAINT search_generation_construction_all_or_none CHECK
        (num_nonnulls(generation_plan_id,registry_id,activation_id,
          target_registry_revision,target_registry_semantic_digest,compilation_id,
          compiler_version,artifact_schema_version,compiled_semantic_digest,
          planning_policy_version,planned_transition,construction_principal_id,
          construction_source_id,construction_request_id) IN (0,14)),
      ADD CONSTRAINT search_generation_target_revision_check
        CHECK (target_registry_revision>0),
      ADD CONSTRAINT search_generation_target_digest_check
        CHECK (target_registry_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD CONSTRAINT search_generation_compiled_digest_check
        CHECK (compiled_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD CONSTRAINT search_generation_compiler_check
        CHECK (compiler_version='1.0'),
      ADD CONSTRAINT search_generation_artifact_schema_check
        CHECK (artifact_schema_version='1.0'),
      ADD CONSTRAINT search_generation_planning_policy_check
        CHECK (planning_policy_version='generation-planning/1.0'),
      ADD CONSTRAINT search_generation_planned_transition_check
        CHECK (planned_transition='construct_generation'),
      ADD CONSTRAINT search_generation_one_plan UNIQUE (tenant_id,generation_plan_id),
      ADD CONSTRAINT search_generation_plan_provenance_fk FOREIGN KEY
        (tenant_id,generation_plan_id,registry_id,activation_id,
         target_registry_revision,target_registry_semantic_digest,compilation_id,
         compiler_version,artifact_schema_version,compiled_semantic_digest,
         planning_policy_version,planned_transition)
        REFERENCES platform.generation_plan
        (tenant_id,plan_id,registry_id,activation_id,target_revision,
         target_semantic_digest,compilation_id,compiler_version,artifact_schema_version,
         compiled_semantic_digest,planning_policy_version,transition)
        ON DELETE RESTRICT""")

    op.execute("DROP TRIGGER guard_generation_transition ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_transition()")
    _generation_transition_guard()
    op.execute("""CREATE TRIGGER guard_generation_transition BEFORE UPDATE
      ON platform.search_generation FOR EACH ROW
      EXECUTE FUNCTION platform.guard_generation_transition()""")
    op.execute("""CREATE FUNCTION platform.guard_generation_construction() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      IF NEW.generation_plan_id IS NOT NULL AND
         (NEW.state<>'creating' OR NEW.version<>1 OR NEW.epoch<>1
          OR NEW.seed_cursor IS NOT NULL OR NEW.seeding_complete
          OR NEW.activated_at IS NOT NULL OR NEW.retained_at IS NOT NULL
          OR NEW.retired_at IS NOT NULL OR NEW.schema_version<>'title-index-v1')
      THEN RAISE EXCEPTION 'Constructed generation must begin unexecuted'; END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_construction BEFORE INSERT
      ON platform.search_generation FOR EACH ROW
      EXECUTE FUNCTION platform.guard_generation_construction()""")

    op.execute("""CREATE POLICY generation_construction_insert ON platform.search_generation
      FOR INSERT TO search_app WITH CHECK
        (tenant_id=current_setting('app.tenant_id',true)
         AND generation_plan_id IS NOT NULL
         AND construction_source_id=current_setting('app.source_id',true))""")
    op.execute("""GRANT INSERT
      (placement_bucket,tenant_id,generation_id,physical_index,generation_plan_id,
       registry_id,activation_id,target_registry_revision,target_registry_semantic_digest,
       compilation_id,compiler_version,artifact_schema_version,compiled_semantic_digest,
       planning_policy_version,planned_transition,construction_principal_id,
       construction_source_id,construction_request_id)
      ON platform.search_generation TO search_app""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT FROM platform.search_generation WHERE generation_plan_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Retain durable generation construction provenance';
      END IF; END $$""")
    op.execute("REVOKE INSERT ON platform.search_generation FROM search_app")
    op.execute("DROP POLICY generation_construction_insert ON platform.search_generation")
    op.execute("DROP TRIGGER guard_generation_construction ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_construction()")
    op.execute("DROP TRIGGER guard_generation_transition ON platform.search_generation")
    op.execute("DROP FUNCTION platform.guard_generation_transition()")
    _legacy_generation_transition_guard()
    op.execute("""CREATE TRIGGER guard_generation_transition BEFORE UPDATE
      ON platform.search_generation FOR EACH ROW
      EXECUTE FUNCTION platform.guard_generation_transition()""")
    op.execute("""ALTER TABLE platform.search_generation
      DROP CONSTRAINT search_generation_plan_provenance_fk,
      DROP CONSTRAINT search_generation_one_plan,
      DROP CONSTRAINT search_generation_planned_transition_check,
      DROP CONSTRAINT search_generation_planning_policy_check,
      DROP CONSTRAINT search_generation_artifact_schema_check,
      DROP CONSTRAINT search_generation_compiler_check,
      DROP CONSTRAINT search_generation_compiled_digest_check,
      DROP CONSTRAINT search_generation_target_digest_check,
      DROP CONSTRAINT search_generation_target_revision_check,
      DROP CONSTRAINT search_generation_construction_all_or_none,
      DROP COLUMN construction_request_id,
      DROP COLUMN construction_source_id,
      DROP COLUMN construction_principal_id,
      DROP COLUMN planned_transition,
      DROP COLUMN planning_policy_version,
      DROP COLUMN compiled_semantic_digest,
      DROP COLUMN artifact_schema_version,
      DROP COLUMN compiler_version,
      DROP COLUMN compilation_id,
      DROP COLUMN target_registry_semantic_digest,
      DROP COLUMN target_registry_revision,
      DROP COLUMN activation_id,
      DROP COLUMN registry_id,
      DROP COLUMN generation_plan_id""")
    op.execute("""ALTER TABLE platform.generation_plan
      DROP CONSTRAINT generation_plan_construction_key""")
