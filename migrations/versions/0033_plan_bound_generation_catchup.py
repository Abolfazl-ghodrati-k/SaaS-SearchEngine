"""Immutable bounded catch-up for plan-bound generation population."""

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.generation_catchup
      ADD COLUMN generation_plan_id text,
      ADD COLUMN physical_index text,
      ADD COLUMN generation_version bigint CHECK (generation_version>0),
      ADD COLUMN index_contract_digest text
        CHECK (index_contract_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD COLUMN rebuild_baseline_digest text
        CHECK (rebuild_baseline_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD COLUMN target_digest text
        CHECK (target_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD COLUMN requested_principal_id text,
      ADD COLUMN requested_request_id text,
      ADD COLUMN index_verified_at timestamptz,
      ADD COLUMN converged_requirement_count bigint NOT NULL DEFAULT 0
        CHECK (converged_requirement_count>=0),
      ADD CONSTRAINT generation_catchup_plan_fields_all_or_none CHECK
        (num_nonnulls(generation_plan_id,physical_index,generation_version,
          index_contract_digest,rebuild_baseline_digest,target_digest,
          requested_principal_id,requested_request_id) IN (0,8)),
      ADD CONSTRAINT generation_catchup_plan_fk FOREIGN KEY
        (tenant_id,generation_plan_id)
        REFERENCES platform.generation_plan(tenant_id,plan_id) ON DELETE RESTRICT,
      ADD CONSTRAINT generation_catchup_plan_completion_proof CHECK
        (generation_plan_id IS NULL OR status<>'caught_up'
          OR (phase='done' AND index_verified_at IS NOT NULL))""")
    op.execute("""CREATE INDEX generation_catchup_plan_lookup
      ON platform.generation_catchup (tenant_id,generation_plan_id)
      WHERE generation_plan_id IS NOT NULL""")

    op.execute("""CREATE FUNCTION platform.guard_plan_generation_catchup()
      RETURNS trigger LANGUAGE plpgsql AS $$
      DECLARE generation record; rebuild record; construction record;
      BEGIN
      IF TG_OP='UPDATE' THEN
        IF OLD.generation_plan_id IS NOT NULL AND
          ROW(NEW.placement_bucket,NEW.tenant_id,NEW.generation_id,
              NEW.generation_epoch,NEW.schema_version,NEW.placement_epoch,
              NEW.requested_by_source_id,NEW.starting_boundary,NEW.target_boundary,
              NEW.changed_scopes,NEW.generation_plan_id,NEW.physical_index,
              NEW.generation_version,NEW.index_contract_digest,
              NEW.rebuild_baseline_digest,NEW.target_digest,
              NEW.requested_principal_id,NEW.requested_request_id,NEW.requested_at)
          IS DISTINCT FROM
          ROW(OLD.placement_bucket,OLD.tenant_id,OLD.generation_id,
              OLD.generation_epoch,OLD.schema_version,OLD.placement_epoch,
              OLD.requested_by_source_id,OLD.starting_boundary,OLD.target_boundary,
              OLD.changed_scopes,OLD.generation_plan_id,OLD.physical_index,
              OLD.generation_version,OLD.index_contract_digest,
              OLD.rebuild_baseline_digest,OLD.target_digest,
              OLD.requested_principal_id,OLD.requested_request_id,OLD.requested_at)
        THEN RAISE EXCEPTION 'Plan-bound catch-up identity and boundaries are immutable'; END IF;
        IF OLD.generation_plan_id IS NOT NULL AND NEW.status='caught_up'
          AND OLD.status<>'caught_up' THEN
          IF NEW.phase<>'done' OR NEW.completed_at IS NULL OR NEW.index_verified_at IS NULL
            OR NEW.converged_requirement_count<>(SELECT count(*)
              FROM platform.generation_rebuild_item b
              WHERE (b.placement_bucket,b.tenant_id,b.generation_id)=
                (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id))
            OR EXISTS (SELECT FROM platform.generation_rebuild_item b
              LEFT JOIN platform.index_progress p
                USING (placement_bucket,tenant_id,generation_id,item_id)
              WHERE (b.placement_bucket,b.tenant_id,b.generation_id)=
                (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id)
                AND (p.item_id IS NULL
                  OR p.projection_revision<b.required_projection_revision
                  OR (p.projection_revision=b.required_projection_revision AND
                    (p.canonical_revision<b.required_canonical_revision
                      OR p.incarnation<>b.required_incarnation
                      OR p.materialization_hash<>b.required_materialization_hash))))
          THEN RAISE EXCEPTION 'Plan-bound catch-up completion proof is incomplete'; END IF;
        END IF;
        RETURN NEW;
      END IF;
      IF NEW.generation_plan_id IS NULL THEN RETURN NEW; END IF;
      SELECT * INTO generation FROM platform.search_generation
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      SELECT * INTO rebuild FROM platform.generation_rebuild
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      SELECT * INTO construction FROM platform.generation_index_construction
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      IF generation.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR generation.physical_index IS DISTINCT FROM NEW.physical_index
        OR generation.version IS DISTINCT FROM NEW.generation_version
        OR generation.epoch IS DISTINCT FROM NEW.generation_epoch
        OR generation.schema_version IS DISTINCT FROM NEW.schema_version
        OR generation.state<>'building' OR generation.seed_cursor IS NOT NULL
        OR generation.seeding_complete
        OR rebuild.status<>'rebuilt' OR rebuild.completed_at IS NULL
        OR rebuild.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR rebuild.physical_index IS DISTINCT FROM NEW.physical_index
        OR rebuild.generation_version IS DISTINCT FROM NEW.generation_version
        OR rebuild.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
        OR rebuild.baseline_digest IS DISTINCT FROM NEW.rebuild_baseline_digest
        OR rebuild.boundary IS DISTINCT FROM NEW.starting_boundary
        OR construction.status<>'completed' OR construction.verified_at IS NULL
        OR construction.completed_at IS NULL
        OR construction.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR construction.physical_index IS DISTINCT FROM NEW.physical_index
        OR construction.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
      THEN RAISE EXCEPTION 'Plan-bound catch-up provenance is incoherent'; END IF;
      IF jsonb_array_length(NEW.starting_boundary)=0
        OR jsonb_array_length(NEW.starting_boundary)<>jsonb_array_length(NEW.target_boundary)
        OR EXISTS (SELECT FROM jsonb_array_elements(NEW.starting_boundary) b
          LEFT JOIN jsonb_array_elements(NEW.target_boundary) t
            ON t->>'source_id'=b->>'source_id' AND t->>'scope_id'=b->>'scope_id'
          WHERE t IS NULL
            OR (t->>'mutation_revision')::bigint<(b->>'mutation_revision')::bigint
            OR t->>'authority_generation'<>b->>'authority_generation'
            OR t->>'scope_epoch'<>b->>'scope_epoch'
            OR t->>'placement_epoch'<>b->>'placement_epoch')
        OR EXISTS (SELECT FROM jsonb_array_elements(NEW.target_boundary) t
          LEFT JOIN jsonb_array_elements(NEW.starting_boundary) b
            ON t->>'source_id'=b->>'source_id' AND t->>'scope_id'=b->>'scope_id'
          WHERE b IS NULL)
      THEN RAISE EXCEPTION 'Plan-bound catch-up target is not a compatible baseline successor'; END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_plan_generation_catchup
      BEFORE INSERT OR UPDATE ON platform.generation_catchup
      FOR EACH ROW EXECUTE FUNCTION platform.guard_plan_generation_catchup()""")
    op.execute("""GRANT UPDATE(index_verified_at,converged_requirement_count)
      ON platform.generation_catchup TO search_worker""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT FROM platform.generation_catchup
        WHERE generation_plan_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Retain plan-bound generation catch-up evidence';
      END IF; END $$""")
    op.execute("""REVOKE UPDATE(index_verified_at,converged_requirement_count)
      ON platform.generation_catchup FROM search_worker""")
    op.execute("DROP TRIGGER guard_plan_generation_catchup ON platform.generation_catchup")
    op.execute("DROP FUNCTION platform.guard_plan_generation_catchup()")
    op.execute("DROP INDEX platform.generation_catchup_plan_lookup")
    op.execute("""ALTER TABLE platform.generation_catchup
      DROP CONSTRAINT generation_catchup_plan_completion_proof,
      DROP CONSTRAINT generation_catchup_plan_fk,
      DROP CONSTRAINT generation_catchup_plan_fields_all_or_none,
      DROP COLUMN converged_requirement_count,
      DROP COLUMN index_verified_at,
      DROP COLUMN requested_request_id,
      DROP COLUMN requested_principal_id,
      DROP COLUMN target_digest,
      DROP COLUMN rebuild_baseline_digest,
      DROP COLUMN index_contract_digest,
      DROP COLUMN generation_version,
      DROP COLUMN physical_index,
      DROP COLUMN generation_plan_id""")
