"""Private generation-compatible vector resource ownership and publication progress."""

from alembic import op

revision = "0106"
down_revision = "0105"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.hybrid_vector_index (
      placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,
      physical_index text NOT NULL CHECK(physical_index ~ '^sp-hybrid-v1-[a-f0-9]{32}-[a-f0-9]{24}$'),
      generation_version bigint NOT NULL CHECK(generation_version>0),
      generation_epoch bigint NOT NULL CHECK(generation_epoch>0),
      control_epoch bigint NOT NULL CHECK(control_epoch>0),
      space_id text NOT NULL,compiled_semantic_digest text NOT NULL,
      mapping_digest text NOT NULL CHECK(mapping_digest ~ '^sha256:[a-f0-9]{64}$'),
      physical_uuid text CHECK(length(physical_uuid) BETWEEN 1 AND 128),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(placement_bucket,tenant_id,generation_id,physical_index),
      UNIQUE(physical_index),
      FOREIGN KEY(placement_bucket,tenant_id,generation_id,space_id)
        REFERENCES platform.hybrid_generation(placement_bucket,tenant_id,generation_id,space_id)
    )""")
    op.execute("""CREATE TABLE platform.hybrid_vector_progress (
      placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,
      physical_index text NOT NULL,item_id text NOT NULL,
      document_version bigint NOT NULL CHECK(document_version>0),
      document_sha256 text NOT NULL CHECK(document_sha256 ~ '^sha256:[a-f0-9]{64}$'),
      state text NOT NULL CHECK(state IN ('indexed','quarantined')),
      error_code text,recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(placement_bucket,tenant_id,generation_id,physical_index,item_id),
      FOREIGN KEY(placement_bucket,tenant_id,generation_id,physical_index)
        REFERENCES platform.hybrid_vector_index,
      FOREIGN KEY(placement_bucket,tenant_id,item_id) REFERENCES platform.item_materialization,
      CHECK((state='quarantined')=(error_code IS NOT NULL))
    )""")
    for table in ("hybrid_vector_index", "hybrid_vector_progress"):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_app,search_worker")
        op.execute(f"GRANT SELECT,INSERT ON platform.{table} TO search_worker")
        op.execute(f"""CREATE POLICY worker_tenant ON platform.{table} TO search_worker
          USING(tenant_id=current_setting('app.tenant_id',true))
          WITH CHECK(tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT UPDATE(physical_uuid) ON platform.hybrid_vector_index TO search_worker")
    op.execute("""GRANT UPDATE(document_version,document_sha256,state,error_code,recorded_at)
      ON platform.hybrid_vector_progress TO search_worker""")
    op.execute("""CREATE FUNCTION platform.hybrid_vector_identity() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$ BEGIN
        IF (to_jsonb(NEW)-'physical_uuid') IS DISTINCT FROM (to_jsonb(OLD)-'physical_uuid')
          OR (OLD.physical_uuid IS NOT NULL AND NEW.physical_uuid IS DISTINCT FROM OLD.physical_uuid)
        THEN RAISE EXCEPTION 'Vector index ownership and physical UUID are immutable'; END IF;
        RETURN NEW;
      END $$""")
    op.execute("""CREATE TRIGGER immutable BEFORE UPDATE ON platform.hybrid_vector_index
      FOR EACH ROW EXECUTE FUNCTION platform.hybrid_vector_identity()""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.hybrid_vector_identity() FROM PUBLIC,search_app,search_worker"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.hybrid_vector_index) THEN
      RAISE EXCEPTION 'Preserve vector resource ownership and progress before downgrade';
      END IF; END $$""")
    op.execute("DROP TABLE platform.hybrid_vector_progress")
    op.execute("DROP TABLE platform.hybrid_vector_index")
    op.execute("DROP FUNCTION platform.hybrid_vector_identity()")
