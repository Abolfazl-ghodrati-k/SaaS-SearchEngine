"""Plan-bound durable generation rebuild and initial population evidence."""

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.generation_rebuild
      ADD COLUMN generation_plan_id text,
      ADD COLUMN physical_index text,
      ADD COLUMN generation_version bigint CHECK (generation_version>0),
      ADD COLUMN index_contract_digest text
        CHECK (index_contract_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD COLUMN baseline_digest text
        CHECK (baseline_digest ~ '^sha256:[0-9a-f]{64}$'),
      ADD COLUMN baseline_item_upper_bound text NOT NULL DEFAULT '',
      ADD COLUMN requested_principal_id text,
      ADD COLUMN requested_request_id text,
      ADD COLUMN index_verified_at timestamptz,
      ADD COLUMN populated_count bigint NOT NULL DEFAULT 0 CHECK (populated_count>=0),
      ADD CONSTRAINT generation_rebuild_plan_fields_all_or_none CHECK
        (num_nonnulls(generation_plan_id,physical_index,generation_version,
          index_contract_digest,baseline_digest,requested_principal_id,
          requested_request_id) IN (0,7)),
      ADD CONSTRAINT generation_rebuild_plan_fk FOREIGN KEY
        (tenant_id,generation_plan_id)
        REFERENCES platform.generation_plan(tenant_id,plan_id) ON DELETE RESTRICT,
      ADD CONSTRAINT generation_rebuild_completion_proof CHECK
        (generation_plan_id IS NULL OR status<>'rebuilt' OR index_verified_at IS NOT NULL)""")
    op.execute("""CREATE INDEX generation_rebuild_plan_lookup
      ON platform.generation_rebuild (tenant_id,generation_plan_id)
      WHERE generation_plan_id IS NOT NULL""")

    op.execute("""CREATE FUNCTION platform.guard_generation_rebuild()
      RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE generation record; construction record; BEGIN
      IF TG_OP='UPDATE' THEN
        IF ROW(NEW.placement_bucket,NEW.tenant_id,NEW.generation_id,
               NEW.generation_epoch,NEW.schema_version,NEW.placement_epoch,
               NEW.requested_by_source_id,NEW.boundary,NEW.generation_plan_id,
               NEW.physical_index,NEW.generation_version,NEW.index_contract_digest,
               NEW.baseline_digest,NEW.baseline_item_upper_bound,
               NEW.requested_principal_id,NEW.requested_request_id,NEW.requested_at)
           IS DISTINCT FROM
           ROW(OLD.placement_bucket,OLD.tenant_id,OLD.generation_id,
               OLD.generation_epoch,OLD.schema_version,OLD.placement_epoch,
               OLD.requested_by_source_id,OLD.boundary,OLD.generation_plan_id,
               OLD.physical_index,OLD.generation_version,OLD.index_contract_digest,
               OLD.baseline_digest,OLD.baseline_item_upper_bound,
               OLD.requested_principal_id,OLD.requested_request_id,OLD.requested_at)
        THEN RAISE EXCEPTION 'Generation rebuild identity and baseline are immutable'; END IF;
        RETURN NEW;
      END IF;
      IF NEW.generation_plan_id IS NULL THEN RETURN NEW; END IF;
      SELECT * INTO generation FROM platform.search_generation
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      SELECT * INTO construction FROM platform.generation_index_construction
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      IF NOT FOUND OR generation.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR generation.physical_index IS DISTINCT FROM NEW.physical_index
        OR generation.version IS DISTINCT FROM NEW.generation_version
        OR generation.epoch IS DISTINCT FROM NEW.generation_epoch
        OR generation.schema_version IS DISTINCT FROM NEW.schema_version
        OR generation.state<>'building' OR generation.seed_cursor IS NOT NULL
        OR generation.seeding_complete OR construction.status<>'completed'
        OR construction.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR construction.physical_index IS DISTINCT FROM NEW.physical_index
        OR construction.index_contract_digest IS DISTINCT FROM NEW.index_contract_digest
        OR construction.verified_at IS NULL OR construction.completed_at IS NULL THEN
        RAISE EXCEPTION 'Generation rebuild provenance is incoherent';
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_rebuild
      BEFORE INSERT OR UPDATE ON platform.generation_rebuild
      FOR EACH ROW EXECUTE FUNCTION platform.guard_generation_rebuild()""")
    op.execute("""GRANT UPDATE(index_verified_at,populated_count)
      ON platform.generation_rebuild TO search_worker""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT FROM platform.generation_rebuild
        WHERE generation_plan_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Retain plan-bound generation rebuild evidence';
      END IF; END $$""")
    op.execute(
        "REVOKE UPDATE(index_verified_at,populated_count) ON platform.generation_rebuild FROM search_worker"
    )
    op.execute("DROP TRIGGER guard_generation_rebuild ON platform.generation_rebuild")
    op.execute("DROP FUNCTION platform.guard_generation_rebuild()")
    op.execute("DROP INDEX platform.generation_rebuild_plan_lookup")
    op.execute("""ALTER TABLE platform.generation_rebuild
      DROP CONSTRAINT generation_rebuild_completion_proof,
      DROP CONSTRAINT generation_rebuild_plan_fk,
      DROP CONSTRAINT generation_rebuild_plan_fields_all_or_none,
      DROP COLUMN populated_count,
      DROP COLUMN index_verified_at,
      DROP COLUMN requested_request_id,
      DROP COLUMN requested_principal_id,
      DROP COLUMN baseline_item_upper_bound,
      DROP COLUMN baseline_digest,
      DROP COLUMN index_contract_digest,
      DROP COLUMN generation_version,
      DROP COLUMN physical_index,
      DROP COLUMN generation_plan_id""")
