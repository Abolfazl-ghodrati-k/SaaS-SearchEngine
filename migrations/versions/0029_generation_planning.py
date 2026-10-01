"""Immutable execution-free generation plans bound to current serving evidence."""

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.serving_compatibility_analysis ADD CONSTRAINT
      serving_compatibility_planning_key UNIQUE
        (tenant_id,analysis_id,registry_id,activation_id,target_revision,
         target_semantic_digest,compilation_id,compiler_version,artifact_schema_version,
         compiled_semantic_digest,baseline_kind,serving_fence,algorithm_version,
         classification,policy_reason)""")
    op.execute("""CREATE TABLE platform.generation_plan (
      tenant_id text NOT NULL,
      plan_id text NOT NULL CHECK (length(plan_id) BETWEEN 1 AND 128),
      registry_id text NOT NULL CHECK (length(registry_id) BETWEEN 1 AND 128),
      activation_id text NOT NULL CHECK (length(activation_id) BETWEEN 1 AND 128),
      target_revision bigint NOT NULL CHECK (target_revision>0),
      target_semantic_digest text NOT NULL
        CHECK (target_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      compilation_id text NOT NULL CHECK (length(compilation_id) BETWEEN 1 AND 128),
      compiler_version text NOT NULL CHECK (compiler_version='1.0'),
      artifact_schema_version text NOT NULL CHECK (artifact_schema_version='1.0'),
      compiled_semantic_digest text NOT NULL
        CHECK (compiled_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      compatibility_analysis_id text NOT NULL
        CHECK (length(compatibility_analysis_id) BETWEEN 1 AND 128),
      compatibility_algorithm_version text NOT NULL
        CHECK (compatibility_algorithm_version='serving-1.0'),
      compatibility_classification text NOT NULL
        CHECK (compatibility_classification IN ('initial_configuration','rebuild_required')),
      policy_reason text NOT NULL
        CHECK (policy_reason IN ('no_serving_generation','legacy_requires_reconstruction')),
      baseline_id text,
      baseline_kind text NOT NULL CHECK (baseline_kind IN ('bootstrap','legacy_fixed_runtime')),
      baseline_semantic_digest text
        CHECK (baseline_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      serving_history_count bigint CHECK (serving_history_count>=0),
      serving_fence text NOT NULL CHECK (serving_fence ~ '^sha256:[0-9a-f]{64}$'),
      planning_policy_version text NOT NULL
        CHECK (planning_policy_version='generation-planning/1.0'),
      transition text NOT NULL CHECK (transition='construct_generation'),
      principal_id text NOT NULL,source_id text NOT NULL,request_id text NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (tenant_id,plan_id),
      FOREIGN KEY (tenant_id,registry_id,activation_id,target_revision)
        REFERENCES platform.lexical_registry_activation_intent
          (tenant_id,registry_id,activation_id,registry_revision),
      FOREIGN KEY (tenant_id,compilation_id,registry_id,target_revision,
        target_semantic_digest,compiler_version,artifact_schema_version,
        compiled_semantic_digest)
        REFERENCES platform.lexical_registry_compilation
          (tenant_id,compilation_id,registry_id,registry_revision,
           registry_semantic_digest,compiler_version,artifact_schema_version,
           compiled_semantic_digest),
      FOREIGN KEY (tenant_id,compatibility_analysis_id,registry_id,activation_id,
        target_revision,target_semantic_digest,compilation_id,compiler_version,
        artifact_schema_version,compiled_semantic_digest,baseline_kind,serving_fence,
        compatibility_algorithm_version,compatibility_classification,policy_reason)
        REFERENCES platform.serving_compatibility_analysis
          (tenant_id,analysis_id,registry_id,activation_id,target_revision,
           target_semantic_digest,compilation_id,compiler_version,artifact_schema_version,
           compiled_semantic_digest,baseline_kind,serving_fence,algorithm_version,
           classification,policy_reason),
      CHECK ((baseline_kind='bootstrap' AND baseline_id IS NULL
        AND baseline_semantic_digest IS NULL AND serving_history_count IS NOT NULL
        AND compatibility_classification='initial_configuration'
        AND policy_reason='no_serving_generation')
      OR (baseline_kind='legacy_fixed_runtime' AND baseline_id IS NOT NULL
        AND baseline_semantic_digest IS NOT NULL AND serving_history_count IS NULL
        AND compatibility_classification='rebuild_required'
        AND policy_reason='legacy_requires_reconstruction'))
    )""")
    op.execute("""CREATE INDEX generation_plan_activation_idx
      ON platform.generation_plan (tenant_id,registry_id,activation_id,created_at)""")
    op.execute("""CREATE FUNCTION platform.guard_generation_plan() RETURNS trigger
      LANGUAGE plpgsql AS $$ DECLARE evidence record; BEGIN
      PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || NEW.tenant_id,0));
      SELECT * INTO evidence FROM platform.serving_compatibility_analysis
        WHERE tenant_id=NEW.tenant_id AND analysis_id=NEW.compatibility_analysis_id;
      IF NOT FOUND
        OR evidence.registry_id IS DISTINCT FROM NEW.registry_id
        OR evidence.activation_id IS DISTINCT FROM NEW.activation_id
        OR evidence.target_revision IS DISTINCT FROM NEW.target_revision
        OR evidence.target_semantic_digest IS DISTINCT FROM NEW.target_semantic_digest
        OR evidence.compilation_id IS DISTINCT FROM NEW.compilation_id
        OR evidence.compiler_version IS DISTINCT FROM NEW.compiler_version
        OR evidence.artifact_schema_version IS DISTINCT FROM NEW.artifact_schema_version
        OR evidence.compiled_semantic_digest IS DISTINCT FROM NEW.compiled_semantic_digest
        OR evidence.baseline_id IS DISTINCT FROM NEW.baseline_id
        OR evidence.baseline_kind IS DISTINCT FROM NEW.baseline_kind
        OR evidence.baseline_semantic_digest IS DISTINCT FROM NEW.baseline_semantic_digest
        OR evidence.serving_history_count IS DISTINCT FROM NEW.serving_history_count
        OR evidence.serving_fence IS DISTINCT FROM NEW.serving_fence
        OR evidence.algorithm_version IS DISTINCT FROM NEW.compatibility_algorithm_version
        OR evidence.classification IS DISTINCT FROM NEW.compatibility_classification
        OR evidence.policy_reason IS DISTINCT FROM NEW.policy_reason THEN
        RAISE EXCEPTION 'Generation plan evidence is incoherent';
      END IF;
      IF NEW.baseline_kind='bootstrap' THEN
        IF EXISTS (SELECT FROM platform.search_generation
          WHERE tenant_id=NEW.tenant_id AND state='active')
          OR NEW.serving_history_count<>(SELECT count(*) FROM platform.search_generation
            WHERE tenant_id=NEW.tenant_id AND activated_at IS NOT NULL) THEN
          RAISE EXCEPTION 'Generation plan serving fence is stale';
        END IF;
      ELSE
        IF NOT EXISTS (SELECT FROM platform.serving_baseline b
          JOIN platform.search_generation g
            ON (g.placement_bucket,g.tenant_id,g.generation_id)=
               (b.placement_bucket,b.tenant_id,b.generation_id)
          WHERE b.tenant_id=NEW.tenant_id AND b.baseline_id=NEW.baseline_id
            AND b.baseline_semantic_digest=NEW.baseline_semantic_digest
            AND g.state='active' AND g.version=b.generation_version
            AND g.epoch=b.generation_epoch AND g.activated_at=b.generation_activated_at) THEN
          RAISE EXCEPTION 'Generation plan serving baseline is stale';
        END IF;
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_plan BEFORE INSERT
      ON platform.generation_plan FOR EACH ROW EXECUTE FUNCTION platform.guard_generation_plan()""")
    op.execute("ALTER TABLE platform.generation_plan ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_plan FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY tenant_scope ON platform.generation_plan TO search_app
      USING (tenant_id=current_setting('app.tenant_id',true))
      WITH CHECK (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT SELECT,INSERT ON platform.generation_plan TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT FROM platform.generation_plan) THEN
        RAISE EXCEPTION 'Retain generation plan history';
      END IF; END $$""")
    op.execute("DROP TABLE platform.generation_plan")
    op.execute("DROP FUNCTION platform.guard_generation_plan()")
    op.execute("""ALTER TABLE platform.serving_compatibility_analysis
      DROP CONSTRAINT serving_compatibility_planning_key""")
