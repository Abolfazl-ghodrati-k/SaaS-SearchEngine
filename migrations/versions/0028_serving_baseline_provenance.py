"""Immutable fixed-runtime serving observations and serving-aware compatibility."""

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

# Frozen migration data: never import a potentially newer runtime implementation.
LEGACY_CONTRACT = """{
  "analyzer":"catalog_text_v1","boolean_fields":["searchable"],
  "caller_filters":[],"caller_sorts":[],"char_mapping":["U+200C=>U+0020"],
  "dynamic":"strict","facets":[],"index_schema":"title-index-v1",
  "internal_max_result_limit":100,
  "keyword_fields":["schema_version","tenant_id","item_id","incarnation","projection_hash","lifecycle"],
  "long_fields":["canonical_revision","projection_revision"],
  "mandatory_filters":["tenant_id=authenticated_tenant","lifecycle=active","searchable=true"],
  "number_of_replicas":0,"number_of_shards":1,"numeric_coercion":false,
  "pagination":"first_page_only_no_cursor","public_result_limit":20,"query_max_length":256,
  "query_normalization":"NFC_then_strip_reject_blank","runtime_contract_schema_version":"1.0",
  "runtime_contract_version":"fixed_catalog_runtime/1.0","search_mode":"match_default_or",
  "searchable_fields":["title"],"sort":["_score:desc","item_id:asc"],"surface":"catalog",
  "token_filters":["lowercase","decimal_digit","arabic_normalization","persian_normalization"],
  "tokenizer":"standard","visibility":"canonical_active_incarnation_revision_and_visibility_proof"
}"""
LEGACY_DIGEST = "sha256:2b34d46d03e90579b996cb8664be638d1ab828dc6a89b4f381b4d22eb43deab9"


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.lexical_registry_compilation ADD CONSTRAINT
      compilation_provenance_key UNIQUE (tenant_id,compilation_id,registry_id,
        registry_revision,registry_semantic_digest,compiler_version,
        artifact_schema_version,compiled_semantic_digest)""")
    op.execute("""ALTER TABLE platform.generation_transition ADD CONSTRAINT
      generation_transition_state_key UNIQUE
        (placement_bucket,tenant_id,generation_id,version,state)""")
    op.execute("""CREATE TABLE platform.serving_baseline (
      tenant_id text NOT NULL, baseline_id text NOT NULL CHECK (length(baseline_id) BETWEEN 1 AND 128),
      placement_bucket smallint NOT NULL, generation_id uuid NOT NULL,
      generation_version bigint NOT NULL CHECK (generation_version>0),
      generation_epoch bigint NOT NULL CHECK (generation_epoch>0),
      generation_state text NOT NULL DEFAULT 'active' CHECK (generation_state='active'),
      generation_activated_at timestamptz NOT NULL,
      kind text NOT NULL CHECK (kind IN ('legacy_fixed_runtime','compiled_registry_runtime')),
      runtime_contract jsonb,
      baseline_semantic_digest text NOT NULL CHECK (baseline_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      registry_id text, registry_revision bigint, registry_semantic_digest text,
      compilation_id text, compiler_version text, artifact_schema_version text,
      compiled_semantic_digest text,
      principal_id text NOT NULL,source_id text NOT NULL,request_id text NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (tenant_id,baseline_id),
      UNIQUE (tenant_id,baseline_id,kind,baseline_semantic_digest),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      FOREIGN KEY (placement_bucket,tenant_id,generation_id,generation_version,generation_state)
        REFERENCES platform.generation_transition
          (placement_bucket,tenant_id,generation_id,version,state) ON DELETE RESTRICT,
      FOREIGN KEY (tenant_id,compilation_id,registry_id,registry_revision,
        registry_semantic_digest,compiler_version,artifact_schema_version,compiled_semantic_digest)
        REFERENCES platform.lexical_registry_compilation
          (tenant_id,compilation_id,registry_id,registry_revision,registry_semantic_digest,
           compiler_version,artifact_schema_version,compiled_semantic_digest),
      CHECK ((kind='legacy_fixed_runtime' AND runtime_contract IS NOT NULL
        AND jsonb_typeof(runtime_contract)='object'
        AND runtime_contract->>'runtime_contract_schema_version' IS NOT DISTINCT FROM '1.0'
        AND runtime_contract->>'runtime_contract_version' IS NOT DISTINCT FROM 'fixed_catalog_runtime/1.0'
        AND registry_id IS NULL AND registry_revision IS NULL AND registry_semantic_digest IS NULL
        AND compilation_id IS NULL AND compiler_version IS NULL AND artifact_schema_version IS NULL
        AND compiled_semantic_digest IS NULL)
      OR (kind='compiled_registry_runtime' AND runtime_contract IS NULL
        AND registry_id IS NOT NULL AND registry_revision IS NOT NULL
        AND registry_semantic_digest IS NOT NULL AND compilation_id IS NOT NULL
        AND compiler_version IS NOT NULL AND artifact_schema_version IS NOT NULL
        AND compiled_semantic_digest IS NOT NULL
        AND baseline_semantic_digest=compiled_semantic_digest))
    )""")
    op.get_bind().exec_driver_sql(f"""ALTER TABLE platform.serving_baseline ADD CONSTRAINT fixed_runtime_semantics
      CHECK (kind<>'legacy_fixed_runtime' OR
        (runtime_contract='{LEGACY_CONTRACT}'::jsonb AND baseline_semantic_digest='{LEGACY_DIGEST}'))""")
    op.execute("""CREATE TABLE platform.serving_compatibility_analysis (
      tenant_id text NOT NULL, analysis_id text NOT NULL CHECK (length(analysis_id) BETWEEN 1 AND 128),
      activation_id text NOT NULL,registry_id text NOT NULL,target_revision bigint NOT NULL,
      target_semantic_digest text NOT NULL,compilation_id text NOT NULL,
      compiler_version text NOT NULL,artifact_schema_version text NOT NULL,
      compiled_semantic_digest text NOT NULL,
      baseline_id text,baseline_kind text NOT NULL,baseline_semantic_digest text,
      serving_history_count bigint,serving_fence text NOT NULL CHECK (serving_fence ~ '^sha256:[0-9a-f]{64}$'),
      algorithm_version text NOT NULL DEFAULT 'serving-1.0' CHECK (algorithm_version='serving-1.0'),
      classification text NOT NULL,policy_reason text NOT NULL,
      principal_id text NOT NULL,source_id text NOT NULL,request_id text NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (tenant_id,analysis_id),
      FOREIGN KEY (tenant_id,registry_id,activation_id,target_revision)
        REFERENCES platform.lexical_registry_activation_intent
          (tenant_id,registry_id,activation_id,registry_revision),
      FOREIGN KEY (tenant_id,compilation_id,registry_id,target_revision,
        target_semantic_digest,compiler_version,artifact_schema_version,compiled_semantic_digest)
        REFERENCES platform.lexical_registry_compilation
          (tenant_id,compilation_id,registry_id,registry_revision,registry_semantic_digest,
           compiler_version,artifact_schema_version,compiled_semantic_digest),
      FOREIGN KEY (tenant_id,baseline_id,baseline_kind,baseline_semantic_digest)
        REFERENCES platform.serving_baseline (tenant_id,baseline_id,kind,baseline_semantic_digest),
      CHECK ((baseline_kind='bootstrap' AND baseline_id IS NULL AND baseline_semantic_digest IS NULL
        AND serving_history_count IS NOT NULL AND serving_history_count>=0
        AND classification='initial_configuration' AND policy_reason='no_serving_generation')
      OR (baseline_kind='legacy_fixed_runtime' AND baseline_id IS NOT NULL
        AND baseline_semantic_digest IS NOT NULL AND serving_history_count IS NULL
        AND classification='rebuild_required' AND policy_reason='legacy_requires_reconstruction'))
    )""")
    # The same lock is used by all generation activation/retirement paths. INSERT
    # guards also protect clients that bypass the Python service.
    op.execute("""CREATE FUNCTION platform.guard_serving_baseline() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || NEW.tenant_id,0));
      IF NEW.kind<>'legacy_fixed_runtime' THEN
        RAISE EXCEPTION 'Compiled runtime admission requires future trusted generation construction';
      END IF;
      IF NOT EXISTS (SELECT FROM platform.search_generation g
        WHERE g.tenant_id=NEW.tenant_id AND g.placement_bucket=NEW.placement_bucket
        AND g.generation_id=NEW.generation_id AND g.state='active'
        AND g.version=NEW.generation_version AND g.epoch=NEW.generation_epoch
        AND g.activated_at=NEW.generation_activated_at AND g.schema_version='title-index-v1') THEN
        RAISE EXCEPTION 'Serving generation fence changed';
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_serving_baseline BEFORE INSERT ON platform.serving_baseline
      FOR EACH ROW EXECUTE FUNCTION platform.guard_serving_baseline()""")
    op.execute("""CREATE FUNCTION platform.guard_serving_compatibility() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN
      PERFORM pg_advisory_xact_lock(hashtextextended('index-generation:' || NEW.tenant_id,0));
      IF NEW.baseline_kind='bootstrap' THEN
        IF EXISTS (SELECT FROM platform.search_generation WHERE tenant_id=NEW.tenant_id AND state='active')
          OR NEW.serving_history_count<>(SELECT count(*) FROM platform.search_generation
            WHERE tenant_id=NEW.tenant_id AND activated_at IS NOT NULL) THEN
          RAISE EXCEPTION 'Bootstrap serving fence changed';
        END IF;
      ELSE
        IF NOT EXISTS (SELECT FROM platform.serving_baseline b JOIN platform.search_generation g
          ON (g.placement_bucket,g.tenant_id,g.generation_id)=(b.placement_bucket,b.tenant_id,b.generation_id)
          WHERE b.tenant_id=NEW.tenant_id AND b.baseline_id=NEW.baseline_id
            AND g.state='active' AND g.version=b.generation_version AND g.epoch=b.generation_epoch
            AND g.activated_at=b.generation_activated_at) THEN
          RAISE EXCEPTION 'Serving baseline is stale';
        END IF;
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_serving_compatibility BEFORE INSERT
      ON platform.serving_compatibility_analysis FOR EACH ROW
      EXECUTE FUNCTION platform.guard_serving_compatibility()""")
    for table in ("serving_baseline", "serving_compatibility_analysis"):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY tenant_scope ON platform.{table} TO search_app
          USING (tenant_id=current_setting('app.tenant_id',true))
          WITH CHECK (tenant_id=current_setting('app.tenant_id',true))""")
        op.execute(f"GRANT SELECT,INSERT ON platform.{table} TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT FROM platform.serving_baseline)
        OR EXISTS (SELECT FROM platform.serving_compatibility_analysis) THEN
        RAISE EXCEPTION 'Retain serving provenance and compatibility history';
      END IF; END $$""")
    op.execute("DROP TABLE platform.serving_compatibility_analysis")
    op.execute("DROP TABLE platform.serving_baseline")
    op.execute("DROP FUNCTION platform.guard_serving_compatibility()")
    op.execute("DROP FUNCTION platform.guard_serving_baseline()")
    op.execute(
        "ALTER TABLE platform.generation_transition DROP CONSTRAINT generation_transition_state_key"
    )
    op.execute(
        "ALTER TABLE platform.lexical_registry_compilation DROP CONSTRAINT compilation_provenance_key"
    )
