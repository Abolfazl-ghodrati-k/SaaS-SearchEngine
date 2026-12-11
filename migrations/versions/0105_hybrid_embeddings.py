"""Opt-in generation-pinned asynchronous embedding work and content cache."""

from alembic import op

revision = "0105"
down_revision = "0104"
branch_labels = None
depends_on = None

TABLES = ("hybrid_generation", "hybrid_embedding_cache", "hybrid_embedding_work")


def upgrade() -> None:
    op.execute("""CREATE FUNCTION platform.hybrid_valid_vector(vector jsonb, dimensions integer)
      RETURNS boolean LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
      DECLARE component jsonb; value double precision; squared double precision := 0;
      BEGIN
        IF jsonb_typeof(vector)<>'array' OR dimensions NOT BETWEEN 1 AND 4096 THEN RETURN false; END IF;
        IF jsonb_array_length(vector)<>dimensions THEN RETURN false; END IF;
        FOR component IN SELECT * FROM jsonb_array_elements(vector) LOOP
          IF jsonb_typeof(component)<>'number' THEN RETURN false; END IF;
          value := component::text::double precision;
          IF NOT (value BETWEEN -1.00001 AND 1.00001) THEN RETURN false; END IF;
          squared := squared + value*value;
        END LOOP;
        RETURN squared BETWEEN 0.99998 AND 1.00002;
      EXCEPTION WHEN numeric_value_out_of_range THEN RETURN false;
      END $$""")
    op.execute("""CREATE TABLE platform.hybrid_generation (
      placement_bucket smallint NOT NULL, tenant_id text NOT NULL, generation_id uuid NOT NULL,
      space_id text NOT NULL CHECK(space_id ~ '^sha256:[a-f0-9]{64}$'),
      manifest jsonb NOT NULL CHECK(jsonb_typeof(manifest)='object'),
      enabled boolean NOT NULL DEFAULT false,
      control_epoch bigint NOT NULL DEFAULT 1 CHECK(control_epoch>0),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(placement_bucket,tenant_id,generation_id),
      UNIQUE(placement_bucket,tenant_id,generation_id,space_id),
      FOREIGN KEY(placement_bucket,tenant_id,generation_id)
        REFERENCES platform.search_generation ON DELETE CASCADE
    )""")
    op.execute("""CREATE TABLE platform.hybrid_embedding_cache (
      placement_bucket smallint NOT NULL, tenant_id text NOT NULL, source_id text NOT NULL,
      space_id text NOT NULL CHECK(space_id ~ '^sha256:[a-f0-9]{64}$'),
      input_sha256 text NOT NULL CHECK(input_sha256 ~ '^sha256:[a-f0-9]{64}$'),
      dimensions integer NOT NULL CHECK(dimensions BETWEEN 1 AND 4096),
      vector jsonb NOT NULL CHECK(platform.hybrid_valid_vector(vector,dimensions)),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(placement_bucket,tenant_id,source_id,space_id,input_sha256),
      FOREIGN KEY(tenant_id,placement_bucket) REFERENCES platform.tenant(tenant_id,placement_bucket),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE
    )""")
    op.execute("""CREATE TABLE platform.hybrid_embedding_work (
      placement_bucket smallint NOT NULL, tenant_id text NOT NULL, generation_id uuid NOT NULL,
      item_id text NOT NULL, source_id text NOT NULL, space_id text NOT NULL,
      generation_epoch bigint NOT NULL CHECK(generation_epoch>0),
      generation_version bigint NOT NULL CHECK(generation_version>0),
      control_epoch bigint NOT NULL CHECK(control_epoch>0),
      incarnation uuid NOT NULL, projection_revision bigint NOT NULL CHECK(projection_revision>0),
      input_text text CHECK(length(input_text) BETWEEN 1 AND 4224),
      input_sha256 text CHECK(input_sha256 ~ '^sha256:[a-f0-9]{64}$'),
      result_input_sha256 text,
      state text NOT NULL CHECK(state IN ('pending','processing','retry_wait','completed','skipped','quarantined')),
      attempts integer NOT NULL DEFAULT 0 CHECK(attempts>=0),
      worker_id text, lease_token uuid, lease_until timestamptz,
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      last_error_code text, completed_at timestamptz,
      PRIMARY KEY(placement_bucket,tenant_id,generation_id,item_id),
      FOREIGN KEY(placement_bucket,tenant_id,generation_id,space_id)
        REFERENCES platform.hybrid_generation(placement_bucket,tenant_id,generation_id,space_id) ON DELETE CASCADE,
      FOREIGN KEY(placement_bucket,tenant_id,item_id) REFERENCES platform.item_materialization ON DELETE CASCADE,
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE,
      FOREIGN KEY(placement_bucket,tenant_id,source_id,space_id,result_input_sha256)
        REFERENCES platform.hybrid_embedding_cache DEFERRABLE INITIALLY DEFERRED,
      CHECK((input_text IS NULL)=(input_sha256 IS NULL)),
      CHECK(state IN ('skipped','quarantined') OR input_text IS NOT NULL),
      CHECK((state='completed')=(result_input_sha256 IS NOT NULL)),
      CHECK(result_input_sha256 IS NULL OR result_input_sha256=input_sha256),
      CHECK((state='completed')=(completed_at IS NOT NULL)),
      CHECK((state='processing' AND worker_id IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
        OR (state<>'processing' AND worker_id IS NULL AND lease_token IS NULL AND lease_until IS NULL))
    )""")
    op.execute("""CREATE INDEX hybrid_embedding_due ON platform.hybrid_embedding_work
      (tenant_id,generation_id,next_attempt_at) WHERE state IN ('pending','retry_wait')""")
    op.execute("""CREATE INDEX hybrid_embedding_expired ON platform.hybrid_embedding_work
      (tenant_id,generation_id,lease_until) WHERE state='processing'""")
    for table in TABLES:
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_app,search_worker")
        op.execute(f"GRANT SELECT,INSERT ON platform.{table} TO search_worker")
        op.execute(f"""CREATE POLICY worker_tenant ON platform.{table} TO search_worker
          USING(tenant_id=current_setting('app.tenant_id',true))
          WITH CHECK(tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT UPDATE(enabled,control_epoch) ON platform.hybrid_generation TO search_worker")
    op.execute("""GRANT UPDATE(source_id,generation_epoch,generation_version,control_epoch,incarnation,projection_revision,
      input_text,input_sha256,result_input_sha256,state,attempts,worker_id,lease_token,lease_until,
      next_attempt_at,last_error_code,completed_at) ON platform.hybrid_embedding_work TO search_worker""")
    op.execute("""CREATE FUNCTION platform.hybrid_immutable() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$ BEGIN
        RAISE EXCEPTION 'Embedding manifests and cached vectors are immutable'; END $$""")
    op.execute("""CREATE TRIGGER immutable BEFORE UPDATE OF placement_bucket,tenant_id,generation_id,
      space_id,manifest ON platform.hybrid_generation FOR EACH ROW
      EXECUTE FUNCTION platform.hybrid_immutable()""")
    op.execute("""CREATE TRIGGER immutable BEFORE UPDATE ON platform.hybrid_embedding_cache
      FOR EACH ROW EXECUTE FUNCTION platform.hybrid_immutable()""")
    for function in ("hybrid_immutable()", "hybrid_valid_vector(jsonb,integer)"):
        op.execute(
            f"REVOKE ALL ON FUNCTION platform.{function} FROM PUBLIC,search_app,search_worker"
        )
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.hybrid_valid_vector(jsonb,integer) TO search_worker"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.hybrid_generation)
        OR EXISTS(SELECT FROM platform.hybrid_embedding_cache) THEN
        RAISE EXCEPTION 'Preserve embedding bindings and cached vectors before downgrade';
      END IF; END $$""")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE platform.{table}")
    op.execute("DROP FUNCTION platform.hybrid_immutable()")
    op.execute("DROP FUNCTION platform.hybrid_valid_vector(jsonb,integer)")
