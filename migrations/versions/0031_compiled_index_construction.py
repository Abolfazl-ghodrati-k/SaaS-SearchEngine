"""Leased, recoverable compiled OpenSearch index construction."""

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

TENANT = "tenant_id=current_setting('app.tenant_id',true)"


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.generation_index_construction (
      placement_bucket smallint NOT NULL,
      tenant_id text NOT NULL,
      generation_id uuid NOT NULL,
      generation_plan_id text NOT NULL,
      physical_index text NOT NULL,
      generation_version bigint NOT NULL CHECK (generation_version>0),
      generation_epoch bigint NOT NULL CHECK (generation_epoch>0),
      compilation_id text NOT NULL CHECK (length(compilation_id) BETWEEN 1 AND 128),
      compiler_version text NOT NULL CHECK (compiler_version='1.0'),
      artifact_schema_version text NOT NULL CHECK (artifact_schema_version='1.0'),
      compiled_semantic_digest text NOT NULL
        CHECK (compiled_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
      index_contract_digest text NOT NULL
        CHECK (index_contract_digest ~ '^sha256:[0-9a-f]{64}$'),
      status text NOT NULL DEFAULT 'pending' CHECK
        (status IN ('pending','constructing','retry_wait','completed','failed')),
      attempts bigint NOT NULL DEFAULT 0 CHECK (attempts>=0),
      worker_id text,lease_token uuid,lease_until timestamptz,
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      last_error_code text,
      requested_principal_id text NOT NULL,
      requested_source_id text NOT NULL,
      requested_request_id text NOT NULL,
      requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      started_at timestamptz,verified_at timestamptz,completed_at timestamptz,
      PRIMARY KEY (placement_bucket,tenant_id,generation_id),
      UNIQUE (tenant_id,generation_plan_id),
      UNIQUE (physical_index),
      FOREIGN KEY (placement_bucket,tenant_id,generation_id)
        REFERENCES platform.search_generation ON DELETE RESTRICT,
      CHECK ((status='constructing')=
        (worker_id IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL)),
      CHECK ((status IN ('completed','failed'))=(completed_at IS NOT NULL)),
      CHECK ((status='completed')=(verified_at IS NOT NULL))
    )""")
    op.execute("""CREATE INDEX generation_index_construction_due
      ON platform.generation_index_construction
        (placement_bucket,tenant_id,next_attempt_at,requested_at,generation_id)
      WHERE status IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX generation_index_construction_expired
      ON platform.generation_index_construction
        (placement_bucket,tenant_id,lease_until,generation_id)
      WHERE status='constructing'""")
    op.execute("""CREATE FUNCTION platform.guard_generation_index_construction()
      RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE generation record; BEGIN
      IF TG_OP='UPDATE' THEN
        IF ROW(NEW.placement_bucket,NEW.tenant_id,NEW.generation_id,
               NEW.generation_plan_id,NEW.physical_index,NEW.generation_version,
               NEW.generation_epoch,NEW.compilation_id,NEW.compiler_version,
               NEW.artifact_schema_version,NEW.compiled_semantic_digest,
               NEW.index_contract_digest,NEW.requested_principal_id,
               NEW.requested_source_id,NEW.requested_request_id,NEW.requested_at)
           IS DISTINCT FROM
           ROW(OLD.placement_bucket,OLD.tenant_id,OLD.generation_id,
               OLD.generation_plan_id,OLD.physical_index,OLD.generation_version,
               OLD.generation_epoch,OLD.compilation_id,OLD.compiler_version,
               OLD.artifact_schema_version,OLD.compiled_semantic_digest,
               OLD.index_contract_digest,OLD.requested_principal_id,
               OLD.requested_source_id,OLD.requested_request_id,OLD.requested_at)
        THEN RAISE EXCEPTION 'Index construction identity and provenance are immutable'; END IF;
        RETURN NEW;
      END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended(
        'compiled-index:' || NEW.physical_index,0));
      SELECT * INTO generation FROM platform.search_generation
        WHERE (placement_bucket,tenant_id,generation_id)=
          (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id);
      IF NOT FOUND OR generation.generation_plan_id IS NULL
        OR generation.generation_plan_id IS DISTINCT FROM NEW.generation_plan_id
        OR generation.physical_index IS DISTINCT FROM NEW.physical_index
        OR generation.version IS DISTINCT FROM NEW.generation_version
        OR generation.epoch IS DISTINCT FROM NEW.generation_epoch
        OR generation.compilation_id IS DISTINCT FROM NEW.compilation_id
        OR generation.compiler_version IS DISTINCT FROM NEW.compiler_version
        OR generation.artifact_schema_version IS DISTINCT FROM NEW.artifact_schema_version
        OR generation.compiled_semantic_digest IS DISTINCT FROM NEW.compiled_semantic_digest
        OR generation.state<>'creating' OR generation.seed_cursor IS NOT NULL
        OR generation.seeding_complete OR generation.activated_at IS NOT NULL
        OR generation.retained_at IS NOT NULL OR generation.retired_at IS NOT NULL THEN
        RAISE EXCEPTION 'Index construction generation provenance is incoherent';
      END IF;
      IF EXISTS (SELECT FROM platform.search_generation other
        WHERE other.physical_index=NEW.physical_index
          AND (other.placement_bucket,other.tenant_id,other.generation_id)<>
              (NEW.placement_bucket,NEW.tenant_id,NEW.generation_id)) THEN
        RAISE EXCEPTION 'Physical index identity is not globally owned';
      END IF;
      RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER guard_generation_index_construction
      BEFORE INSERT OR UPDATE ON platform.generation_index_construction
      FOR EACH ROW EXECUTE FUNCTION platform.guard_generation_index_construction()""")
    op.execute("ALTER TABLE platform.generation_index_construction ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.generation_index_construction FORCE ROW LEVEL SECURITY")
    op.execute(f"""CREATE POLICY generation_index_construction_app
      ON platform.generation_index_construction TO search_app
      USING ({TENANT}) WITH CHECK
        ({TENANT} AND requested_source_id=current_setting('app.source_id',true))""")
    op.execute(f"""CREATE POLICY generation_index_construction_worker
      ON platform.generation_index_construction TO search_worker
      USING ({TENANT}) WITH CHECK ({TENANT})""")
    op.execute("GRANT SELECT,INSERT ON platform.generation_index_construction TO search_app")
    op.execute("GRANT SELECT ON platform.generation_index_construction TO search_worker")
    op.execute("""GRANT UPDATE
      (status,attempts,worker_id,lease_token,lease_until,next_attempt_at,last_error_code,
       started_at,verified_at,completed_at)
      ON platform.generation_index_construction TO search_worker""")
    for table in (
        "generation_plan",
        "lexical_registry_compilation",
        "lexical_registry_revision",
    ):
        op.execute(f"""CREATE POLICY compiled_index_worker_tenant ON platform.{table}
          FOR SELECT TO search_worker USING ({TENANT})""")
        op.execute(f"GRANT SELECT ON platform.{table} TO search_worker")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT FROM platform.generation_index_construction) THEN
        RAISE EXCEPTION 'Retain compiled index construction evidence';
      END IF; END $$""")
    for table in (
        "generation_plan",
        "lexical_registry_compilation",
        "lexical_registry_revision",
    ):
        op.execute(f"DROP POLICY compiled_index_worker_tenant ON platform.{table}")
        op.execute(f"REVOKE SELECT ON platform.{table} FROM search_worker")
    op.execute("DROP TABLE platform.generation_index_construction")
    op.execute("DROP FUNCTION platform.guard_generation_index_construction()")
