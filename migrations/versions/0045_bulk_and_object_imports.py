"""Source-private object manifests, bulk checkpoints and offer-set fencing."""

from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def secure(table: str, grants: str) -> None:
    op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
    scope = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"
    op.execute(
        f"CREATE POLICY owned ON platform.{table} TO search_app USING ({scope}) WITH CHECK ({scope})"
    )
    op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_worker")
    op.execute(f"GRANT {grants} ON platform.{table} TO search_app")


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.catalog_offer_set (
      tenant_id text NOT NULL,source_id text NOT NULL,item_id text NOT NULL,revision bigint NOT NULL CHECK(revision>0),
      PRIMARY KEY(tenant_id,item_id),FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE)""")
    secure("catalog_offer_set", "SELECT,INSERT,UPDATE")
    op.execute(
        "CREATE POLICY projector ON platform.catalog_offer_set TO search_worker USING(tenant_id=current_setting('app.tenant_id',true))"
    )
    op.execute("GRANT SELECT ON platform.catalog_offer_set TO search_worker")
    # Capture create/reparent/delete immediately, independently of asynchronous
    # fan-out; a newly added offer cannot remain absent from a 'current' proof.
    op.execute("""CREATE FUNCTION platform.catalog_offer_set_changed() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog,platform AS $$ BEGIN
        IF TG_OP IN ('UPDATE','DELETE') THEN
          INSERT INTO platform.catalog_offer_set(tenant_id,source_id,item_id,revision)
          VALUES(OLD.tenant_id,OLD.source_id,OLD.item->>'id',1)
          ON CONFLICT(tenant_id,item_id) DO UPDATE SET revision=platform.catalog_offer_set.revision+1;
        END IF;
        IF TG_OP IN ('INSERT','UPDATE') THEN
          INSERT INTO platform.catalog_offer_set(tenant_id,source_id,item_id,revision)
          VALUES(NEW.tenant_id,NEW.source_id,NEW.item->>'id',1)
          ON CONFLICT(tenant_id,item_id) DO UPDATE SET revision=platform.catalog_offer_set.revision+1;
        END IF; RETURN NULL; END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.catalog_offer_set_changed FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER catalog_offer_set_changed AFTER INSERT OR UPDATE OR DELETE ON platform.catalog_offer FOR EACH ROW EXECUTE FUNCTION platform.catalog_offer_set_changed()"
    )
    op.execute("""CREATE TABLE platform.catalog_object (
      tenant_id text NOT NULL,source_id text NOT NULL,object_id uuid NOT NULL,checksum text NOT NULL CHECK(checksum ~ '^[0-9a-f]{64}$'),
      byte_count integer NOT NULL CHECK(byte_count BETWEEN 0 AND 1048576),created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,source_id,object_id),FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE)""")
    secure("catalog_object", "SELECT,INSERT")
    op.execute("""CREATE TABLE platform.bulk_operation (
      tenant_id text NOT NULL,source_id text NOT NULL,operation_id text NOT NULL,principal_id text NOT NULL,
      credential_version bigint NOT NULL,create_hash text NOT NULL,expected_chunks integer NOT NULL CHECK(expected_chunks BETWEEN 0 AND 1000),
      expected_records integer NOT NULL CHECK(expected_records BETWEEN 0 AND 100000),
      state text NOT NULL DEFAULT 'receiving' CHECK(state IN ('receiving','validated','pending','processing','completed','aborted')),
      cursor_chunk integer NOT NULL DEFAULT 0,cursor_record integer NOT NULL DEFAULT 0,
      accepted integer NOT NULL DEFAULT 0,rejected integer NOT NULL DEFAULT 0,
      token uuid,lease_until timestamptz,attempts integer NOT NULL DEFAULT 0,
      PRIMARY KEY(tenant_id,source_id,operation_id),FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE,
      CHECK((state='processing')=(token IS NOT NULL AND lease_until IS NOT NULL)))""")
    secure("bulk_operation", "SELECT,INSERT,UPDATE")
    op.execute("""CREATE TABLE platform.bulk_chunk (
      tenant_id text NOT NULL,source_id text NOT NULL,operation_id text NOT NULL,ordinal integer NOT NULL CHECK(ordinal BETWEEN 0 AND 999),
      object_id uuid NOT NULL,checksum text NOT NULL,record_count integer NOT NULL CHECK(record_count BETWEEN 1 AND 100),
      PRIMARY KEY(tenant_id,source_id,operation_id,ordinal),
      FOREIGN KEY(tenant_id,source_id,operation_id) REFERENCES platform.bulk_operation ON DELETE CASCADE,
      FOREIGN KEY(tenant_id,source_id,object_id) REFERENCES platform.catalog_object)""")
    secure("bulk_chunk", "SELECT,INSERT")
    op.execute("""CREATE TABLE platform.bulk_outcome (
      tenant_id text NOT NULL,source_id text NOT NULL,operation_id text NOT NULL,ordinal integer NOT NULL,record_offset integer NOT NULL,
      outcome jsonb NOT NULL,PRIMARY KEY(tenant_id,source_id,operation_id,ordinal,record_offset),
      FOREIGN KEY(tenant_id,source_id,operation_id) REFERENCES platform.bulk_operation ON DELETE CASCADE)""")
    secure("bulk_outcome", "SELECT,INSERT")
    op.execute("""CREATE FUNCTION platform.catalog_offer_set_proof(p_tenant text,p_item text,p_revision bigint)
      RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      SELECT p_tenant=current_setting('app.tenant_id',true) AND
        EXISTS(SELECT FROM platform.source_registration s WHERE s.tenant_id=p_tenant
          AND s.source_id=current_setting('app.source_id',true) AND s.active
          AND s.principal_id=current_setting('app.principal_id',true)
          AND s.credential_version::text=current_setting('app.credential_version',true)) AND
        COALESCE((SELECT revision FROM platform.catalog_offer_set WHERE tenant_id=p_tenant AND item_id=p_item),0)=p_revision $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.catalog_offer_set_proof FROM PUBLIC,search_worker")
    op.execute("GRANT EXECUTE ON FUNCTION platform.catalog_offer_set_proof TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.bulk_operation) OR EXISTS(SELECT FROM platform.catalog_object)
      OR EXISTS(SELECT FROM platform.catalog_offer_set) THEN RAISE EXCEPTION 'Retain import and offer-set evidence'; END IF; END $$""")
    op.execute("DROP FUNCTION platform.catalog_offer_set_proof")
    op.execute("DROP TRIGGER catalog_offer_set_changed ON platform.catalog_offer")
    op.execute("DROP FUNCTION platform.catalog_offer_set_changed")
    for table in (
        "bulk_outcome",
        "bulk_chunk",
        "bulk_operation",
        "catalog_object",
        "catalog_offer_set",
    ):
        op.execute(f"DROP TABLE platform.{table}")
