"""Immutable plan-bound serving-readiness validation evidence."""

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.generation_validation
      ADD COLUMN validation_id uuid,
      ADD COLUMN generation_plan_id text,
      ADD COLUMN activation_id text,
      ADD COLUMN registry_id text,
      ADD COLUMN registry_revision bigint CHECK (registry_revision>0),
      ADD COLUMN compilation_id text,
      ADD COLUMN compiled_semantic_digest text
        CHECK (compiled_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD COLUMN generation_version bigint CHECK (generation_version>0),
      ADD COLUMN index_contract_digest text
        CHECK (index_contract_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD COLUMN rebuild_baseline_digest text
        CHECK (rebuild_baseline_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD COLUMN catchup_target_digest text
        CHECK (catchup_target_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD COLUMN observation_digest text
        CHECK (observation_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD COLUMN observation_classification text CHECK (observation_classification IN
        ('no_drift','ordinary_drift','authority_invalidation')),
      ADD COLUMN readiness_result text CHECK (readiness_result IN
        ('passed','needs_catchup','invalidated','failed')),
      ADD COLUMN requested_principal_id text,
      ADD COLUMN requested_request_id text,
      ADD COLUMN index_verified_at timestamptz,
      ADD COLUMN convergence_verified_at timestamptz,
      ADD CONSTRAINT generation_validation_plan_fields_all_or_none CHECK
        (num_nonnulls(generation_plan_id,activation_id,registry_id,registry_revision,
          compilation_id,compiled_semantic_digest,generation_version,index_contract_digest,
          rebuild_baseline_digest,catchup_target_digest,observation_digest,
          observation_classification,requested_principal_id,requested_request_id) IN (0,14)),
      ADD CONSTRAINT generation_validation_plan_fk FOREIGN KEY
        (tenant_id,generation_plan_id)
        REFERENCES platform.generation_plan(tenant_id,plan_id) ON DELETE RESTRICT,
      ADD CONSTRAINT generation_validation_plan_result CHECK
        (generation_plan_id IS NULL OR
          ((status IN ('pending','validating','retry_wait') AND readiness_result IS NULL)
           OR (status='validated' AND readiness_result='passed')
           OR (status='stale' AND readiness_result='needs_catchup')
           OR (status='superseded' AND readiness_result='invalidated')
           OR (status='failed' AND readiness_result='failed'))),
      ADD CONSTRAINT generation_validation_plan_pass_proof CHECK
        (generation_plan_id IS NULL OR readiness_result<>'passed'
          OR (phase='done' AND index_verified_at IS NOT NULL
            AND convergence_verified_at IS NOT NULL))""")
    op.execute("""UPDATE platform.generation_validation SET validation_id=(
      substr(md5(tenant_id || ':' || generation_id::text),1,8) || '-' ||
      substr(md5(tenant_id || ':' || generation_id::text),9,4) || '-' ||
      substr(md5(tenant_id || ':' || generation_id::text),13,4) || '-' ||
      substr(md5(tenant_id || ':' || generation_id::text),17,4) || '-' ||
      substr(md5(tenant_id || ':' || generation_id::text),21,12))::uuid""")
    op.execute("ALTER TABLE platform.generation_validation ALTER COLUMN validation_id SET NOT NULL")
    op.execute(
        "ALTER TABLE platform.generation_validation ADD CONSTRAINT generation_validation_id_unique UNIQUE (tenant_id,validation_id)"
    )
    op.execute("""CREATE UNIQUE INDEX generation_validation_plan_lookup
      ON platform.generation_validation (tenant_id,generation_plan_id)
      WHERE generation_plan_id IS NOT NULL""")

    op.execute("""CREATE FUNCTION platform.guard_plan_generation_validation()
      RETURNS trigger LANGUAGE plpgsql AS $$
      DECLARE generation record; construction record; rebuild record; catchup record;
      compatible boolean; changed boolean;
      BEGIN
      IF TG_OP='UPDATE' THEN
        IF OLD.generation_plan_id IS NOT NULL AND
          ROW(NEW.placement_bucket,NEW.tenant_id,NEW.generation_id,NEW.validation_id,
              NEW.generation_epoch,NEW.schema_version,NEW.physical_index,NEW.placement_epoch,
              NEW.requested_by_source_id,NEW.validation_boundary,NEW.generation_plan_id,
              NEW.activation_id,NEW.registry_id,NEW.registry_revision,NEW.compilation_id,
              NEW.compiled_semantic_digest,NEW.generation_version,NEW.index_contract_digest,
              NEW.rebuild_baseline_digest,NEW.catchup_target_digest,NEW.observation_digest,
              NEW.observation_classification,NEW.requested_principal_id,
              NEW.requested_request_id,NEW.requested_at)
          IS DISTINCT FROM
          ROW(OLD.placement_bucket,OLD.tenant_id,OLD.generation_id,OLD.validation_id,
              OLD.generation_epoch,OLD.schema_version,OLD.physical_index,OLD.placement_epoch,
              OLD.requested_by_source_id,OLD.validation_boundary,OLD.generation_plan_id,
              OLD.activation_id,OLD.registry_id,OLD.registry_revision,OLD.compilation_id,
              OLD.compiled_semantic_digest,OLD.generation_version,OLD.index_contract_digest,
              OLD.rebuild_baseline_digest,OLD.catchup_target_digest,OLD.observation_digest,
              OLD.observation_classification,OLD.requested_principal_id,
              OLD.requested_request_id,OLD.requested_at)
        THEN RAISE EXCEPTION 'Plan-bound validation identity and observation are immutable'; END IF;
        RETURN NEW;
      END IF;
      IF NEW.generation_plan_id IS NULL THEN RETURN NEW; END IF;
      SELECT * INTO generation FROM platform.search_generation
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      SELECT * INTO construction FROM platform.generation_index_construction
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      SELECT * INTO rebuild FROM platform.generation_rebuild
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      SELECT * INTO catchup FROM platform.generation_catchup
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      IF generation.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR generation.activation_id IS DISTINCT FROM NEW.activation_id
        OR generation.registry_id IS DISTINCT FROM NEW.registry_id
        OR generation.target_registry_revision IS DISTINCT FROM NEW.registry_revision
        OR generation.compilation_id IS DISTINCT FROM NEW.compilation_id
        OR generation.compiled_semantic_digest IS DISTINCT FROM NEW.compiled_semantic_digest
        OR generation.physical_index IS DISTINCT FROM NEW.physical_index
        OR generation.version IS DISTINCT FROM NEW.generation_version
        OR generation.epoch IS DISTINCT FROM NEW.generation_epoch
        OR generation.schema_version IS DISTINCT FROM NEW.schema_version
        OR generation.state<>'building' OR NOT generation.seeding_complete
        OR construction.status<>'completed' OR construction.verified_at IS NULL
        OR construction.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR construction.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
        OR rebuild.status<>'rebuilt' OR rebuild.completed_at IS NULL
        OR rebuild.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR rebuild.baseline_digest IS DISTINCT FROM NEW.rebuild_baseline_digest
        OR rebuild.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
        OR catchup.status<>'caught_up' OR catchup.completed_at IS NULL
        OR catchup.index_verified_at IS NULL
        OR catchup.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR catchup.target_digest IS DISTINCT FROM NEW.catchup_target_digest
        OR catchup.rebuild_baseline_digest IS DISTINCT FROM NEW.rebuild_baseline_digest
        OR catchup.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
        OR catchup.target_boundary IS NULL
      THEN RAISE EXCEPTION 'Plan-bound validation provenance is incoherent'; END IF;

      compatible := jsonb_array_length(catchup.target_boundary)=jsonb_array_length(NEW.validation_boundary)
        AND NOT EXISTS (SELECT FROM jsonb_array_elements(catchup.target_boundary) c
          LEFT JOIN jsonb_array_elements(NEW.validation_boundary) d
            ON d->>'source_id'=c->>'source_id' AND d->>'scope_id'=c->>'scope_id'
          WHERE d IS NULL OR (d->>'mutation_revision')::bigint<(c->>'mutation_revision')::bigint
            OR d->>'authority_generation'<>c->>'authority_generation'
            OR d->>'scope_epoch'<>c->>'scope_epoch'
            OR d->>'placement_epoch'<>c->>'placement_epoch')
        AND NOT EXISTS (SELECT FROM jsonb_array_elements(NEW.validation_boundary) d
          LEFT JOIN jsonb_array_elements(catchup.target_boundary) c
            ON d->>'source_id'=c->>'source_id' AND d->>'scope_id'=c->>'scope_id'
          WHERE c IS NULL);
      changed := compatible AND EXISTS (SELECT FROM jsonb_array_elements(catchup.target_boundary) c
        JOIN jsonb_array_elements(NEW.validation_boundary) d
          ON d->>'source_id'=c->>'source_id' AND d->>'scope_id'=c->>'scope_id'
        WHERE (d->>'mutation_revision')::bigint>(c->>'mutation_revision')::bigint);
      IF (NEW.observation_classification='no_drift' AND (NOT compatible OR changed))
        OR (NEW.observation_classification='ordinary_drift' AND (NOT compatible OR NOT changed))
        OR (NEW.observation_classification='authority_invalidation' AND compatible)
      THEN RAISE EXCEPTION 'Validation observation classification is incoherent'; END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_plan_generation_validation
      BEFORE INSERT OR UPDATE ON platform.generation_validation
      FOR EACH ROW EXECUTE FUNCTION platform.guard_plan_generation_validation()""")
    op.execute("""GRANT UPDATE(readiness_result,index_verified_at,convergence_verified_at)
      ON platform.generation_validation TO search_worker""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT FROM platform.generation_validation
        WHERE generation_plan_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Retain plan-bound generation validation evidence';
      END IF; END $$""")
    op.execute("""REVOKE UPDATE(readiness_result,index_verified_at,convergence_verified_at)
      ON platform.generation_validation FROM search_worker""")
    op.execute("DROP TRIGGER guard_plan_generation_validation ON platform.generation_validation")
    op.execute("DROP FUNCTION platform.guard_plan_generation_validation()")
    op.execute("DROP INDEX platform.generation_validation_plan_lookup")
    op.execute("""ALTER TABLE platform.generation_validation
      DROP CONSTRAINT generation_validation_id_unique,
      DROP CONSTRAINT generation_validation_plan_pass_proof,
      DROP CONSTRAINT generation_validation_plan_result,
      DROP CONSTRAINT generation_validation_plan_fk,
      DROP CONSTRAINT generation_validation_plan_fields_all_or_none,
      DROP COLUMN convergence_verified_at,
      DROP COLUMN index_verified_at,
      DROP COLUMN requested_request_id,
      DROP COLUMN requested_principal_id,
      DROP COLUMN readiness_result,
      DROP COLUMN observation_classification,
      DROP COLUMN observation_digest,
      DROP COLUMN catchup_target_digest,
      DROP COLUMN rebuild_baseline_digest,
      DROP COLUMN index_contract_digest,
      DROP COLUMN generation_version,
      DROP COLUMN compiled_semantic_digest,
      DROP COLUMN compilation_id,
      DROP COLUMN registry_revision,
      DROP COLUMN registry_id,
      DROP COLUMN activation_id,
      DROP COLUMN generation_plan_id,
      DROP COLUMN validation_id""")
